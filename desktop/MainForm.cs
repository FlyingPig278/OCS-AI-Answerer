using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;

namespace OcsAiAnswerer
{
    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            bool first;
            using (var instance = new Mutex(true, @"Local\OCSAIAnswerer.Desktop", out first))
            using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\OCSAIAnswerer.Show"))
            {
                if (!first)
                {
                    show.Set();
                    return;
                }
                try
                {
                    var app = new Application();
                    string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
                    if (string.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                    var main = new MainWindow(Path.Combine(local, "OCS AI Answerer"), Array.IndexOf(args, "--tray") >= 0);
                    var listener = ThreadPool.RegisterWaitForSingleObject(show,
                        (state, timedOut) => app.Dispatcher.BeginInvoke(new Action(main.Restore)), null, -1, false);
                    try { app.Run(main.Window); }
                    finally { listener.Unregister(null); }
                }
                finally { instance.ReleaseMutex(); }
            }
        }
    }

    internal sealed class ProviderSettings
    {
        internal readonly bool Custom;
        internal readonly bool TextOnly;
        internal readonly bool Thinking;
        internal readonly string Endpoint;
        internal readonly string Model;
        internal readonly string Key;

        internal ProviderSettings(bool custom, string endpoint, string model, string key, bool textOnly = false, bool thinking = false)
        {
            Custom = custom;
            Endpoint = endpoint;
            Model = model;
            Key = key;
            TextOnly = textOnly;
            Thinking = !custom && thinking;
        }

        internal ProviderSettings AsTextOnly()
        {
            return new ProviderSettings(Custom, Endpoint, Model, Key, true, Thinking);
        }

        internal static bool ValidKey(string key)
        {
            if (key.Length == 0) return false;
            foreach (char c in key) if (c < '!' || c > '~') return false;
            return true;
        }

        internal static bool AllowedEndpoint(string address)
        {
            Uri uri;
            if (!Uri.IsWellFormedUriString(address, UriKind.Absolute) || !Uri.TryCreate(address, UriKind.Absolute, out uri) ||
                string.IsNullOrEmpty(uri.Host) || uri.UserInfo.Length != 0 || uri.Fragment.Length != 0) return false;
            if (uri.Scheme == Uri.UriSchemeHttps) return true;
            if (uri.Scheme != Uri.UriSchemeHttp) return false;
            string host = uri.DnsSafeHost;
            return host == "127.0.0.1" || host == "::1" ||
                string.Equals(host, "localhost", StringComparison.OrdinalIgnoreCase);
        }
    }

    internal sealed class SettingsStore
    {
        internal static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly string directory;
        private readonly string file;
        private string token;
        internal string DirectoryPath { get { return directory; } }
        internal int Port { get; set; }

        internal string Token
        {
            get
            {
                if (token == null)
                {
                    var bytes = new byte[32];
                    using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
                    var hex = new StringBuilder(64);
                    foreach (byte value in bytes) hex.Append(value.ToString("x2", CultureInfo.InvariantCulture));
                    token = hex.ToString();
                }
                return token;
            }
        }

        internal SettingsStore(string directory)
        {
            this.directory = directory;
            file = Path.Combine(directory, "desktop-settings.json");
        }

        internal ProviderSettings Load()
        {
            string json;
            try { json = File.ReadAllText(file, Utf8); }
            catch (FileNotFoundException) { return null; }
            catch (DirectoryNotFoundException) { return null; }
            var data = JsonObject.Parse(json);
            string token = JsonObject.Required<string>(data, "token");
            if (token.Length < 32 || token.Length > 128) throw new InvalidDataException();
            foreach (char c in token) if (!Uri.IsHexDigit(c)) throw new InvalidDataException();
            this.token = token;
            bool custom = JsonObject.Required<bool>(data, "custom");
            string endpoint = JsonObject.Required<string>(data, "endpoint");
            string model = JsonObject.Required<string>(data, "model");
            bool textOnly = data.ContainsKey("text_only") && JsonObject.Required<bool>(data, "text_only");
            bool thinking = data.ContainsKey("thinking") && JsonObject.Required<bool>(data, "thinking");
            int port = data.ContainsKey("port") ? JsonObject.Required<int>(data, "port") : 8765;
            if (port < 1 || port > 65535) throw new InvalidDataException();
            Port = port;
            var encrypted = Convert.FromBase64String(JsonObject.Required<string>(data, "protected_key"));
            var key = ProtectedData.Unprotect(encrypted, null, DataProtectionScope.CurrentUser);
            try { return new ProviderSettings(custom, endpoint, model, Utf8.GetString(key), textOnly, thinking); }
            finally { Array.Clear(key, 0, key.Length); }
        }

        internal void Save(ProviderSettings settings)
        {
            byte[] key = Utf8.GetBytes(settings.Key);
            byte[] encrypted;
            try { encrypted = ProtectedData.Protect(key, null, DataProtectionScope.CurrentUser); }
            finally { Array.Clear(key, 0, key.Length); }
            string json = new JavaScriptSerializer().Serialize(new
            {
                custom = settings.Custom, endpoint = settings.Endpoint, model = settings.Model,
                protected_key = Convert.ToBase64String(encrypted), token = Token,
                text_only = settings.TextOnly, thinking = settings.Thinking, port = Port
            });
            Directory.CreateDirectory(directory);
            string temporary = Path.Combine(directory, ".desktop-settings-" + Guid.NewGuid().ToString("N") + ".tmp");
            try
            {
                using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    byte[] bytes = Utf8.GetBytes(json);
                    stream.Write(bytes, 0, bytes.Length);
                    stream.Flush(true);
                }
                if (File.Exists(file)) File.Replace(temporary, file, null);
                else File.Move(temporary, file);
            }
            finally { File.Delete(temporary); }
        }

        internal static bool IsStorageError(Exception ex)
        {
            return ex is IOException || ex is UnauthorizedAccessException || ex is SecurityException ||
                ex is InvalidDataException || ex is CryptographicException || ex is ArgumentException ||
                ex is FormatException || ex is InvalidOperationException;
        }
    }

    internal static class JsonObject
    {
        internal static Dictionary<string, object> Parse(string json)
        {
            var result = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            if (result == null) throw new InvalidDataException();
            return result;
        }

        internal static T Required<T>(Dictionary<string, object> value, string name)
        {
            object field;
            if (!value.TryGetValue(name, out field) || !(field is T)) throw new InvalidDataException();
            return (T)field;
        }
    }

    internal sealed class ServiceRejected : Exception
    {
        internal ServiceRejected(string message) : base(message) { }
    }

    internal sealed class CompanionFault : Exception
    {
        internal CompanionFault(string message) : base(message) { }
    }

    internal sealed class CheckResult
    {
        internal readonly bool Ok;
        internal readonly string Message;

        internal CheckResult(Dictionary<string, object> data)
        {
            Ok = JsonObject.Required<bool>(data, "ok");
            Message = JsonObject.Required<string>(data, "message");
        }
    }

    internal sealed class Reply
    {
        internal readonly bool Running;
        internal readonly bool OcsReceived;
        internal readonly string Content;
        internal readonly CheckResult Text;
        internal readonly CheckResult Image;
        internal readonly Dictionary<string, object> Data;

        internal Reply(string action, Dictionary<string, object> data)
        {
            Data = data;
            if (!JsonObject.Required<bool>(data, "ok"))
            {
                string message = JsonObject.Required<string>(data, "error");
                if (action == "status") throw new InvalidDataException();
                throw new ServiceRejected(message);
            }
            switch (action)
            {
                case "start": case "stop": case "status":
                    Running = JsonObject.Required<bool>(data, "running");
                    OcsReceived = JsonObject.Required<bool>(data, "ocs_received");
                    break;
                case "export":
                    Content = JsonObject.Required<string>(data, "content");
                    if (Content.Length == 0) throw new InvalidDataException();
                    break;
                case "test":
                    Text = new CheckResult(JsonObject.Required<Dictionary<string, object>>(data, "text"));
                    Image = new CheckResult(JsonObject.Required<Dictionary<string, object>>(data, "image"));
                    break;
            }
        }
    }

    internal sealed class Companion
    {
        private readonly object lifecycle = new object();
        private readonly string directory;
        private Child child;
        private bool closed;

        internal Companion(string directory) { this.directory = directory; }

        // The window serializes requests; shutdown can interrupt an exchange.
        internal async Task<Reply> RequestAsync(string action, ProviderSettings settings = null, string token = null,
            bool mayLaunch = false, Dictionary<string, object> fields = null)
        {
            CompanionFault failure;
            using (var cancelDelay = new CancellationTokenSource())
            {
                Task<Reply> exchange = Task.Run(() => Exchange(action, settings, token, mayLaunch, fields, cancelDelay.Token));
                Task delay = Task.Delay(action == "test" ? 75000 : 12000, cancelDelay.Token);
                Task completed = await Task.WhenAny(exchange, delay).ConfigureAwait(false);
                cancelDelay.Cancel();
                if (completed != exchange)
                {
                    await Task.Run(() => Reset(false)).ConfigureAwait(false);
                    try { await exchange.ConfigureAwait(false); }
                    catch (Exception ex) { if (!IsPipeError(ex) && !(ex is ServiceRejected) && !(ex is CompanionFault)) throw; }
                    throw new CompanionFault("本地程序响应超时。请重新启动服务后再试。");
                }
                try { return await exchange.ConfigureAwait(false); }
                catch (CompanionFault ex) { failure = ex; }
                catch (Exception ex)
                {
                    if (!IsPipeError(ex)) throw;
                    failure = new CompanionFault(ex is Win32Exception || ex is UnauthorizedAccessException
                        ? "无法启动内置 Python。请完整解压便携包后再试。"
                        : "本地程序已退出或连接中断。请完整解压便携包后再试。");
                }
            }
            await Task.Run(() => Reset(false)).ConfigureAwait(false);
            throw failure;
        }

        private Reply Exchange(string action, ProviderSettings settings, string token, bool mayLaunch,
            Dictionary<string, object> fields, CancellationToken cancel)
        {
            Child target;
            lock (lifecycle)
            {
                if (closed || cancel.IsCancellationRequested) throw new CompanionFault("本地程序已关闭。");
                if (child == null || child.HasExited)
                {
                    EndChild();
                    if (!mayLaunch) throw new CompanionFault("本地程序已退出。请重新启动服务。");
                    child = new Child(directory);
                }
                target = child;
            }
            var request = fields ?? new Dictionary<string, object>();
            request.Add("action", action);
            if (settings != null)
            {
                request.Add("custom", settings.Custom);
                request.Add("endpoint", settings.Endpoint);
                request.Add("model", settings.Model);
                request.Add("key", settings.Key);
                request.Add("thinking", settings.Thinking);
                if (action == "start") request.Add("text_only", settings.TextOnly);
            }
            if (token != null) request.Add("token", token);
            return target.Exchange(action, request);
        }

        internal void Close() { Reset(true); }

        private void Reset(bool shutdown)
        {
            lock (lifecycle)
            {
                if (shutdown) closed = true;
                EndChild();
            }
        }

        private void EndChild()
        {
            if (child == null) return;
            child.Close();
            child = null;
        }

        private static bool IsPipeError(Exception ex)
        {
            return ex is IOException || ex is InvalidDataException || ex is InvalidOperationException ||
                ex is ArgumentException || ex is Win32Exception || ex is UnauthorizedAccessException;
        }

        private sealed class Child
        {
            private readonly Process process;
            private readonly Stream input;
            private readonly StreamReader output;
            // 0 = idle, 1 = writing, 2 = closed. If a write is blocked, terminate before closing the pipe.
            private int inputState;

            internal Child(string directory)
            {
                string root = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "runtime");
                // Framework Process autoflushes its console-encoded stdin wrapper on creation.
                // Suppress any preamble without changing a console code page; write UTF-8 to the raw pipe below.
                if (Console.InputEncoding.GetPreamble().Length != 0)
                    Console.InputEncoding = new UnicodeEncoding(false, false);
                process = Process.Start(new ProcessStartInfo
                {
                    FileName = Path.Combine(root, "python.exe"),
                    Arguments = "-B -X utf8 -u desktop_service.py \"" + directory + "\"",
                    WorkingDirectory = root,
                    UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                    StandardOutputEncoding = SettingsStore.Utf8, StandardErrorEncoding = SettingsStore.Utf8
                });
                input = process.StandardInput.BaseStream;
                output = process.StandardOutput;
                // Drain stderr so a failing worker cannot fill the pipe. Do not retain its contents.
                process.BeginErrorReadLine();
            }

            internal bool HasExited { get { return process.HasExited; } }

            internal Reply Exchange(string action, Dictionary<string, object> request)
            {
                byte[] bytes = SettingsStore.Utf8.GetBytes(new JavaScriptSerializer().Serialize(request) + "\n");
                if (Interlocked.CompareExchange(ref inputState, 1, 0) != 0) throw new IOException();
                try
                {
                    input.Write(bytes, 0, bytes.Length);
                    input.Flush();
                }
                finally
                {
                    Interlocked.CompareExchange(ref inputState, 0, 1);
                    Array.Clear(bytes, 0, bytes.Length);
                }
                string line = output.ReadLine();
                if (line == null) throw new EndOfStreamException();
                return new Reply(action, JsonObject.Parse(line));
            }

            internal void Close()
            {
                bool idle = Interlocked.Exchange(ref inputState, 2) == 0;
                try
                {
                    if (idle)
                    {
                        try { input.Dispose(); }
                        catch (IOException) { } // The worker may already have closed its end.
                    }
                    if (!process.WaitForExit(idle ? 800 : 0))
                    {
                        try { process.Kill(); }
                        catch (InvalidOperationException) { if (!process.HasExited) throw; }
                        catch (Win32Exception) { if (!process.HasExited) throw; }
                        process.WaitForExit();
                    }
                }
                finally
                {
                    if (!idle) input.Dispose();
                    output.Dispose();
                    process.Dispose();
                }
            }
        }
    }
}

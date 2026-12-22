using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;
using Forms = System.Windows.Forms;
using Fields = System.Collections.Generic.Dictionary<string, object>;

namespace OcsAiAnswerer
{
    internal sealed class MainWindow
    {
        private const string AppName = "OCS AI Answerer";
        private const string RunPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const int PageSize = 30;
        private enum Page { Overview, History, Cache, Settings, Connect, Help }
        private static readonly string[] Subtitles = {
            "本地服务状态、今日搜题用量与 OCS 连接概况。",
            "仅保留本次运行最近 100 条记录，选择一行查看详情，停止服务后清除。",
            "检索与清理本机缓存的题目答案，选择一行查看详情。",
            "配置 AI 服务，验证通过后自动保存，无需安装 Python 或修改配置文件。",
            "将本机题库配置导入 OCS，只需导入一次即可长期复用。",
            "排查本机连接状态、测试模型能力并查看常见问题。"
        };
        private static readonly Assembly Assembly = typeof(MainWindow).Assembly;
        private static readonly Version CurrentVersion = Assembly.GetName().Version;
        private readonly string repository = GetRepository();
        private readonly SettingsStore store;
        private readonly Companion companion;
        private readonly DispatcherTimer timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(3) };
        private readonly Forms.NotifyIcon tray;
        private readonly ListBox nav;
        private readonly DataGrid historyTable, cacheTable;
        private readonly PasswordBox officialKey, customKey;
        private readonly TextBox endpoint, model, query;
        private readonly CheckBox custom, thinking, autoStart;
        internal readonly Window Window;
        private ProviderSettings active, saved, textOnlyCandidate;
        private Companion verifier;
        private Task poll;
        private bool busy, closing, copied, received, startHidden;
        private string lastError = "", cacheQuery = "";
        private int offset;
        private bool Running { get { return active != null; } }
        private Page Current { get { return (Page)nav.SelectedIndex; } }

        internal MainWindow(string directory, bool startHidden)
        {
            this.startHidden = startHidden;
            store = new SettingsStore(directory);
            companion = new Companion(directory);
            using (var xaml = Assembly.GetManifestResourceStream("MainWindow.xaml"))
                Window = (Window)XamlReader.Load(xaml);
            var area = SystemParameters.WorkArea;
            Window.MinWidth = Math.Min(area.Width, Window.MinWidth);
            Window.MinHeight = Math.Min(area.Height, Window.MinHeight);
            Window.Width = Math.Min(area.Width, Window.Width);
            Window.Height = Math.Min(area.Height, Window.Height);
            nav = Get<ListBox>("Nav");
            officialKey = Get<PasswordBox>("OfficialKey");
            customKey = Get<PasswordBox>("CustomKey");
            custom = Get<CheckBox>("Custom");
            thinking = Get<CheckBox>("Thinking");
            autoStart = Get<CheckBox>("AutoStart");
            model = Get<TextBox>("Model");
            endpoint = Get<TextBox>("Endpoint");
            query = Get<TextBox>("Query");
            historyTable = Get<DataGrid>("HistoryTable");
            cacheTable = Get<DataGrid>("CacheTable");
            tray = CreateTray();
            Window.Loaded += LoadSaved;
            Window.Closing += Close;
            Window.StateChanged += (s, e) => { if (Window.WindowState == WindowState.Minimized) Window.Hide(); };
            timer.Tick += Poll;
            nav.SelectionChanged += (s, e) => Navigate();
            Click("Dismiss", () => Feedback(""));
            Click("ToggleService", ToggleService);
            Click("RestartService", RestartService);
            Click("ShowGuide", () => Go(Page.Connect));
            Click("ShowHelp", () => Go(Page.Help));
            Click("ShowCache", () => Go(Page.Cache));
            Click("ErrorHistory", () => Go(Page.History));
            Click("BackSettings", () => Go(Page.Settings));
            Click("Skip", () => Go(Page.Overview));
            Click("Finish", () => Go(Page.Overview));
            Click("CancelEdit", () => { Fill(saved); Go(Page.Overview); });
            Click("GetKey", () => Open("https://platform.deepseek.com/api_keys"));
            Click("OpenOcs", () => Open("https://docs.ocsjs.com/docs/script#quick-install"));
            Click("Validate", Validate);
            Click("TextOnly", () => Run("正在启动文字题服务…", () => ApplyAndSave(textOnlyCandidate)));
            Click("Copy", CopyConfiguration);
            Click("HomeCopy", CopyConfiguration);
            Click("Diagnose", () => Run("正在检查本机连接…", Diagnose));
            Click("Probe", () => Run("正在测试文字和图片能力…", Probe));
            Click("RefreshHistory", () => Run("正在读取记录…", LoadHistory));
            Click("Search", Search);
            Click("Prev", () => Browse(offset - PageSize));
            Click("Next", () => Browse(offset + PageSize));
            Click("Remove", () => Remove(false));
            Click("Clear", () => Remove(true));
            query.KeyDown += (s, e) => { if (e.Key == Key.Enter) { e.Handled = true; Search(); } };
            query.TextChanged += (s, e) => Show("QueryHint", string.IsNullOrEmpty(query.Text));
            historyTable.SelectionChanged += (s, e) => ShowDetail(historyTable, "HistoryDetail");
            cacheTable.SelectionChanged += (s, e) => ShowDetail(cacheTable, "CacheDetail");
            endpoint.TextChanged += (s, e) => { customKey.Clear(); DraftChanged(); };
            model.TextChanged += (s, e) => DraftChanged();
            officialKey.PasswordChanged += (s, e) => DraftChanged();
            customKey.PasswordChanged += (s, e) => DraftChanged();
            custom.Checked += (s, e) => DraftChanged();
            custom.Unchecked += (s, e) => DraftChanged();
            thinking.Click += (s, e) => DraftChanged();
            autoStart.Click += (s, e) => SetAutoStart();
            Click("CheckUpdate", () => Run("正在查询 GitHub Releases…", CheckUpdate));
            Click("Releases", () => Open("https://github.com/" + repository + "/releases/latest"));
            Click("Issues", () => Open("https://github.com/" + repository + "/issues/new/choose"));
            Text("Version", "v" + CurrentVersion.ToString(3) + "  ·  x64");
            foreach (string link in new[] { "CheckUpdate", "Releases", "Issues" }) Show(link, repository != "");
            Text("UpdateStatus", repository == "" ? "本地构建未设置 GitHub 仓库，无法检查更新。" : "仅在手动检查时访问 GitHub，不会自动下载或安装。");
            DraftChanged();
            SetStatus(null);
            Go(Page.Settings);
        }

        private T Get<T>(string id) where T : FrameworkElement { return (T)Window.FindName(id); }
        private void Text(string id, string text) { Get<TextBlock>(id).Text = text; }
        private void Show(string id, bool visible) { Get<FrameworkElement>(id).Visibility = visible ? Visibility.Visible : Visibility.Collapsed; }
        private void Enable(string id, bool enabled) { Get<FrameworkElement>(id).IsEnabled = enabled; }
        private void Click(string id, Action action) { Get<Button>(id).Click += (s, e) => action(); }
        private void Go(Page page) { nav.SelectedIndex = (int)page; }
        private Brush Brush(string key) { return (Brush)Window.FindResource(key); }

        private void Navigate()
        {
            Page page = Current;
            Feedback("");
            foreach (Page item in Enum.GetValues(typeof(Page))) Show(item.ToString(), page == item);
            bool scrollable = page != Page.History && page != Page.Cache;
            Show("Scroll", scrollable);
            if (scrollable) Get<ScrollViewer>("Scroll").ScrollToTop();
            Text("Title", page == Page.Settings && saved == null ? "连接你的 AI 服务" : (string)((ListBoxItem)nav.SelectedItem).Content);
            Text("Subtitle", Subtitles[(int)page]);
            Show("Steps", page == Page.Connect || (page == Page.Settings && saved == null));
            Get<Button>("Validate").IsDefault = page == Page.Settings;
            UpdateConnection();
            if (page == Page.History || page == Page.Cache)
            {
                if (!Running) { Feedback("请先在运行概览启动本地服务。", true); return; }
                if (page == Page.History) Run("正在读取答题记录…", LoadHistory);
                else Search();
            }
        }

        private void Feedback(string message, bool error = false)
        {
            Text("Feedback", message);
            var notice = Get<Border>("Notice");
            notice.Background = Brush(error ? "ErrorSoft" : "InfoSoft");
            notice.BorderBrush = Brush(error ? "ErrorEdge" : "InfoEdge");
            Get<TextBlock>("Feedback").Foreground = Brush(error ? "ErrorText" : "Accent");
            Show("Notice", message != "");
        }

        private async void LoadSaved(object sender, RoutedEventArgs e)
        {
            Window.Loaded -= LoadSaved;
            timer.Start();
            ReadAutoStart();
            try { saved = store.Load(); }
            catch (Exception ex)
            {
                if (!SettingsStore.IsStorageError(ex)) throw;
                Feedback("无法读取本机设置或解锁密钥，请重新填写并验证。", true);
                return;
            }
            if (saved == null) { officialKey.Focus(); return; }
            Fill(saved);
            if (Draft() == null) { saved = null; return; }
            Go(Page.Overview);
            await Perform("正在按已保存的设置启动…", () => Resume(saved));
            if (Running && startHidden && !closing) Window.WindowState = WindowState.Minimized;
        }

        private void Fill(ProviderSettings settings)
        {
            custom.IsChecked = settings.Custom;
            endpoint.Text = settings.Endpoint;
            model.Text = settings.Model;
            officialKey.Password = settings.Custom ? "" : settings.Key;
            customKey.Password = settings.Custom ? settings.Key : "";
            thinking.IsChecked = settings.Thinking;
            DraftChanged();
        }

        private void DraftChanged()
        {
            textOnlyCandidate = null;
            Show("TextOnly", false);
            bool useCustom = custom.IsChecked == true;
            Show("GetKey", !useCustom);
            Show("OfficialFields", !useCustom);
            Show("CustomFields", useCustom);
            Text("ProviderName", useCustom ? "自定义模型服务" : "DeepSeek Flash");
            customKey.IsEnabled = ProviderSettings.AllowedEndpoint(endpoint.Text.Trim());
            Feedback("");
        }

        private ProviderSettings Draft()
        {
            bool useCustom = custom.IsChecked == true;
            var settings = useCustom ? new ProviderSettings(true, endpoint.Text.Trim(), model.Text.Trim(), customKey.Password.Trim())
                : new ProviderSettings(false, "", "", officialKey.Password.Trim(), thinking: thinking.IsChecked == true);
            if (useCustom && !ProviderSettings.AllowedEndpoint(settings.Endpoint))
                return Invalid(endpoint, "请输入完整的 HTTPS 接口地址。仅本机允许 HTTP，地址不能包含用户名、密码或片段。");
            if (useCustom && settings.Model.Length == 0) return Invalid(model, "请输入服务商提供的模型 ID。");
            if (!ProviderSettings.ValidKey(settings.Key)) return Invalid(useCustom ? customKey : officialKey, "请填写 API 密钥，不能含空格或非英文字符。");
            return settings;
        }

        private ProviderSettings Invalid(Control input, string message)
        {
            input.Focus();
            Feedback(message, true);
            return null;
        }

        private void Validate()
        {
            var requested = Draft();
            if (requested == null) return;
            textOnlyCandidate = null;
            Show("TextOnly", false);
            Run("正在向 AI 服务发送文字和图片示例…", async () =>
            {
                Reply result = await Verify(requested);
                if (closing) return;
                if (!result.Text.Ok) Feedback("文字题验证失败：" + result.Text.Message, true);
                else if (!result.Image.Ok)
                {
                    textOnlyCandidate = requested.AsTextOnly();
                    Show("TextOnly", true);
                    Feedback("文字题通过。图片题：" + result.Image.Message + " 可选择「仅用文字题」。", true);
                }
                else await ApplyAndSave(requested);
            });
        }

        // A slow or incompatible provider must not interrupt the active service or its IPC stream.
        private async Task<Reply> Verify(ProviderSettings settings)
        {
            verifier = new Companion(store.DirectoryPath);
            try { return await TestAndClose(verifier, settings); }
            catch (CompanionFault ex) { throw new ServiceRejected(ex.Message); }
            finally { verifier = null; }
        }

        private static async Task<Reply> TestAndClose(Companion instance, ProviderSettings settings)
        {
            try { return await instance.RequestAsync("test", settings, mayLaunch: true).ConfigureAwait(false); }
            finally { instance.Close(); }
        }

        private async Task<Reply> Start(ProviderSettings settings)
        {
            string token;
            try { token = store.Token; }
            catch (CryptographicException) { throw new ServiceRejected("无法生成本机连接凭据，请重启程序。"); }
            var reply = await companion.RequestAsync("start", settings, token, mayLaunch: true,
                fields: new Fields { { "port", store.Port } });
            if (!reply.Running) throw new ServiceRejected("本地服务启动失败，请重试。");
            store.Port = JsonObject.Required<int>(reply.Data, "port");
            return reply;
        }

        private async Task ApplyAndSave(ProviderSettings requested)
        {
            var previous = active;
            Reply reply = await Start(requested);
            if (closing) return;
            bool storageFailure = false;
            try { await Task.Run(() => store.Save(requested)); }
            catch (Exception ex)
            {
                if (!SettingsStore.IsStorageError(ex)) throw;
                storageFailure = true;
            }
            if (closing) return;
            if (storageFailure)
            {
                // C# 5 cannot await inside a catch block. Restore the previous provider before reporting the error.
                const string message = "无法保存设置，请检查本机应用数据目录是否可写。";
                try
                {
                    if (previous == null) SetStatus(await companion.RequestAsync("stop"));
                    else await Resume(previous);
                }
                catch (ServiceRejected ex)
                {
                    SetStatus(reply, requested);
                    throw new ServiceRejected(message + " 无法恢复原服务状态：" + ex.Message);
                }
                throw new ServiceRejected(message);
            }
            bool firstSetup = saved == null;
            saved = requested;
            Fill(requested);
            SetStatus(reply, requested);
            Go(firstSetup || !received ? Page.Connect : Page.Overview);
            Feedback(requested.TextOnly ? "已保存并启动。仅答文字题，图片题将跳过。" : "文字和图片验证通过，已保存并启动。");
        }

        private async Task Resume(ProviderSettings settings) { SetStatus(await Start(settings), settings); }

        private void ToggleService()
        {
            if (Running) Run("正在停止服务…", async () => SetStatus(await companion.RequestAsync("stop")));
            else if (saved != null) Run("正在启动服务…", () => Resume(saved));
            else Go(Page.Settings);
        }

        private void RestartService()
        {
            if (!Running) return;
            var target = active;
            Run("正在重启本地服务…", async () =>
            {
                SetStatus(await companion.RequestAsync("stop"));
                if (closing) return;
                await Resume(target);
            });
        }

        private void CopyConfiguration()
        {
            if (!Running) { ToggleService(); return; }
            Run("正在生成配置…", async () =>
            {
                var reply = await companion.RequestAsync("export");
                if (closing) return;
                try { Clipboard.SetText(reply.Content); }
                catch (ExternalException) { throw new ServiceRejected("剪贴板正被占用，请稍后重新复制。"); }
                copied = true;
                Go(Page.Connect);
                UpdateConnection();
                Feedback("已复制。请粘贴到 OCS 自定义题库；配置含本机连接凭据，请勿分享。");
            });
        }

        private void UpdateConnection()
        {
            string state = !Running ? "服务尚未启动" : received ? "OCS 已连接" : copied ? "已复制，等待 OCS 搜题" : "等待 OCS 首次搜题";
            Text("Connection", state);
            Text("ConnectState", state);
            Brush dot = Brush(!Running ? "Muted" : received ? "Success" : "Warning");
            Get<System.Windows.Shapes.Ellipse>("ConnectionDot").Fill = dot;
            Get<System.Windows.Shapes.Ellipse>("ConnectDot").Fill = dot;
            Get<Button>("Finish").Content = received ? "完成设置，进入概览" : "稍后连接，进入概览";
            Get<Button>("ToggleService").Content = Running ? "停止服务" : saved == null ? "开始设置" : "启动服务";
            foreach (string id in new[] { "Copy", "HomeCopy" })
                Get<Button>(id).Content = Running ? "复制题库配置" : saved == null ? "配置 AI" : "启动服务";
            Text("ImageStep", Running && active.TextOnly ? "当前仅答文字题，图片题会跳过。请将「搜题最大耗时」设为 120 秒。" :
                "回到「高级设置」，开启「图片题优化」，将「搜题最大耗时」设为 120 秒。");
            string selected = Current == Page.Settings ? "StepAI" : received ? "StepDone" : "StepConnect";
            foreach (string id in new[] { "StepAI", "StepConnect", "StepDone" })
            {
                Get<TextBlock>(id).Foreground = Brush(id == selected ? "Accent" : "Muted");
                Get<TextBlock>(id).FontWeight = id == selected ? FontWeights.SemiBold : FontWeights.Normal;
            }
            Show("CancelEdit", saved != null);
            Show("Skip", saved == null);
        }

        private static long Number(Fields fields, string key) { return Convert.ToInt64(fields[key], CultureInfo.InvariantCulture); }
        private static DateTime Timestamp(long seconds) { return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(seconds).ToLocalTime(); }

        private void SetStatus(Reply reply, ProviderSettings settings = null)
        {
            if (closing) return;
            bool wasRunning = Running;
            active = reply == null || !reply.Running ? null : settings ?? active;
            received = Running && reply.OcsReceived;
            if (!Running)
            {
                copied = false;
                historyTable.ItemsSource = cacheTable.ItemsSource = null;
                Text("HistorySummary", "请先启动本地服务。");
                Text("CacheSummary", "请先启动本地服务。");
                Enable("Prev", false); Enable("Next", false); Enable("Clear", false); Enable("Remove", false);
                ShowDetail(historyTable, "HistoryDetail"); ShowDetail(cacheTable, "CacheDetail");
            }
            if (settings != null || wasRunning != Running)
            {
                Text("Diagnosis", "检查本地接口、OCS 搜题状态和最近的服务错误，不会调用 AI。");
                Text("ProbeResult", "");
            }
            Enable("Probe", Running);
            Enable("RefreshHistory", Running); Enable("Search", Running); query.IsEnabled = Running;
            Show("RestartService", Running); Enable("RestartService", Running);
            string state = Running ? "服务运行中" : "服务未启动";
            Text("RunState", state);
            tray.Text = AppName + " · " + state;
            Get<System.Windows.Shapes.Ellipse>("RunDot").Fill = Brush(Running ? "Success" : "Muted");
            var badge = Get<Border>("ServiceBadge");
            badge.Background = Brush(Running ? "SuccessSoft" : "NeutralSoft");
            badge.BorderBrush = Brush(Running ? "SuccessEdge" : "Edge");
            var badgeText = Get<TextBlock>("ServiceBadgeText");
            badgeText.Text = Running ? "运行中" : "未启动";
            badgeText.Foreground = Brush(Running ? "Success" : "Muted");
            string label = Running ? (active.Custom ? active.Model : "DeepSeek Flash") : "本地题库服务";
            Text("ServiceName", label);
            Get<TextBlock>("ServiceName").ToolTip = label;
            Text("Mode", !Running ? (saved == null ? "先配置 AI 服务，再连接 OCS。" : "已保存配置，可直接启动本地服务。") :
                (active.TextOnly ? "仅文字题" : "文字和图片") + (active.Custom ? "" : active.Thinking ? "  ·  深度思考" : "  ·  快速模式") + "  ·  127.0.0.1:" + store.Port);
            Text("Requests", Running ? Number(reply.Data, "today_requests").ToString("N0") : "—");
            Text("Hits", Running ? Number(reply.Data, "today_hits").ToString("N0") : "—");
            Text("Calls", Running ? Number(reply.Data, "today_calls").ToString("N0") : "—");
            Text("Tokens", Running ? Number(reply.Data, "today_tokens").ToString("N0") : "—");
            Text("CacheCount", Running ? "本机已存储 " + Number(reply.Data, "cache_count").ToString("N0") + " 条缓存（含过期条目）" : "启动后可查看和管理本机缓存");
            long last = Running ? Number(reply.Data, "last_at") : 0;
            Text("LastRequest", last > 0 ? "最近一次搜题：" + Timestamp(last).ToString("MM-dd HH:mm:ss") :
                received ? "已收到 OCS 请求，正在处理。" : "复制配置并在浏览器中实际搜题后，才能确认连接。");
            lastError = Running ? (string)reply.Data["last_error"] : "";
            Text("LastError", lastError); Show("ErrorCard", lastError != "");
            UpdateConnection();
        }

        private async void Run(string message, Func<Task> operation) { await Perform(message, operation); }

        private async Task Perform(string message, Func<Task> operation)
        {
            if (busy || closing) return;
            busy = true;
            nav.IsEnabled = false; Enable("ContentArea", false);
            Get<ProgressBar>("Progress").IsIndeterminate = true;
            Show("Progress", true); Feedback(message);
            try
            {
                bool neededService = Running;
                if (poll != null) await poll;
                if (closing || (neededService && !Running)) return;
                await operation();
                if (Get<TextBlock>("Feedback").Text == message) Feedback("");
            }
            catch (ServiceRejected ex) { Feedback(ex.Message, true); }
            catch (CompanionFault ex) { SetStatus(null); Feedback(ex.Message, true); }
            finally
            {
                busy = false;
                nav.IsEnabled = true; Enable("ContentArea", true);
                Get<ProgressBar>("Progress").IsIndeterminate = false;
                Show("Progress", false);
            }
        }

        private async void Poll(object sender, EventArgs e)
        {
            if (busy || closing || !Running || poll != null || !Window.IsVisible) return;
            poll = Refresh();
            await poll;
            poll = null;
        }

        private async Task Refresh()
        {
            try { SetStatus(await companion.RequestAsync("status")); }
            catch (CompanionFault ex) { SetStatus(null); Feedback(ex.Message, true); }
        }

        private async Task Diagnose()
        {
            if (!Running) { Text("Diagnosis", "本地服务未启动。请先到「运行概览」启动，或在「模型设置」填写密钥。"); return; }
            await Refresh();
            if (!Running || closing) return;
            string local;
            using (var client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false }))
            {
                client.Timeout = TimeSpan.FromSeconds(3);
                try
                {
                    var body = await client.GetStringAsync("http://127.0.0.1:" + store.Port + "/health");
                    local = JsonObject.Required<bool>(JsonObject.Parse(body), "ok") ? "本机接口正常" : "本机接口未就绪";
                }
                catch (HttpRequestException) { local = "本机接口无法访问，请检查端口 " + store.Port; }
                catch (TaskCanceledException) { local = "本机接口响应超时，请重启服务"; }
                catch (Exception ex)
                {
                    if (!SettingsStore.IsStorageError(ex)) throw;
                    local = "端口 " + store.Port + " 响应异常，请检查是否启动了其他程序";
                }
            }
            Text("Diagnosis", local + "。\n" + (received ? "已收到通过本机凭据验证的搜题请求。" : "未收到 OCS 搜题，请重新导入配置并搜题。") +
                "\n" + (lastError == "" ? "本次运行尚未记录错误。" : "本次运行最近错误：" + lastError));
        }

        private async Task Probe()
        {
            Text("ProbeResult", "");
            var result = await Verify(active);
            Text("ProbeResult", "文字题：" + result.Text.Message + "\n图片题：" + result.Image.Message);
        }

        private sealed class Row
        {
            internal readonly string Key;
            public string Time { get; private set; }
            public string Date { get; private set; }
            public string Title { get; private set; }
            public string Answer { get; private set; }
            public string Source { get; private set; }
            public string Elapsed { get; private set; }

            internal Row(Fields fields)
            {
                DateTime at = Timestamp(Number(fields, "at"));
                Date = at.ToString("yyyy-MM-dd HH:mm"); Time = at.ToString("HH:mm:ss");
                Title = (string)fields["title"]; Answer = (string)fields["answer"];
                if (fields.ContainsKey("key")) { Key = (string)fields["key"]; return; }
                switch ((string)fields["source"])
                {
                    case "ai": Source = "AI"; break;
                    case "cache": Source = "缓存"; break;
                    case "skipped": Source = "跳过"; break;
                    case "error": Source = "失败"; break;
                }
                Elapsed = (Number(fields, "elapsed_ms") / 1000.0).ToString("0.00") + " 秒";
            }
        }

        private static List<Row> Rows(Reply reply)
        {
            var result = new List<Row>();
            foreach (Fields fields in (object[])reply.Data["rows"]) result.Add(new Row(fields));
            return result;
        }

        private void ShowDetail(DataGrid table, string detail)
        {
            var row = table.SelectedItem as Row;
            if (table == cacheTable) Enable("Remove", row != null);
            Show(detail, row != null);
            Get<TextBox>(detail).Text = row == null ? "" : "题目：" + row.Title + "\n" +
                (row.Source == "失败" || row.Source == "跳过" ? "原因：" : "答案：") + row.Answer;
        }

        private async Task LoadHistory()
        {
            var rows = Rows(await companion.RequestAsync("history"));
            historyTable.ItemsSource = rows;
            Text("HistorySummary", rows.Count == 0 ? "还没有搜题记录。请在 OCS 中发起一次搜题。" : "最近 " + rows.Count + " 条，按完成时间倒序排列");
        }

        private void Search()
        {
            if (!Running) return;
            cacheQuery = query.Text.Trim();
            Browse(0);
        }

        private void Browse(int start) { Run("正在读取本机缓存…", () => LoadCache(start)); }

        private async Task LoadCache(int start)
        {
            var response = await companion.RequestAsync("cache", fields: new Fields { { "query", cacheQuery }, { "offset", start } });
            int total = (int)Number(response.Data, "total");
            if (start > 0 && start >= total) { await LoadCache(Math.Max(0, total - 1) / PageSize * PageSize); return; }
            offset = start;
            var rows = Rows(response);
            cacheTable.ItemsSource = rows;
            Text("CacheSummary", total == 0 ? (cacheQuery == "" ? "暂无缓存" : "没有匹配的缓存") :
                string.Format("第 {0}–{1} 条，共 {2} 条", start + 1, start + rows.Count, total));
            Enable("Prev", offset > 0); Enable("Next", offset + PageSize < total);
            Enable("Clear", total > 0 || cacheQuery != "");
        }

        private void Remove(bool all)
        {
            var selected = cacheTable.SelectedItem as Row;
            if (!all && selected == null) return;
            string question = all ? "清空所有模型的本机缓存？这也会删除当前搜索结果之外的条目。" : "删除选中的本机缓存？";
            if (MessageBox.Show(Window, question + "\n此操作不可撤销。", AppName, MessageBoxButton.YesNo,
                MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
            Run("正在更新缓存…", async () =>
            {
                if (all) await companion.RequestAsync("clear_cache");
                else await companion.RequestAsync("delete_cache", fields: new Fields { { "key", selected.Key } });
                await LoadCache(all ? 0 : offset);
                await Refresh();
            });
        }

        private static string GetRepository()
        {
            foreach (AssemblyMetadataAttribute item in Assembly.GetCustomAttributes(typeof(AssemblyMetadataAttribute), false))
                if (item.Key == "Repository") return item.Value;
            return "";
        }

        private async Task CheckUpdate()
        {
            // Framework csc builds otherwise inherit legacy TLS defaults on some Windows versions.
            ServicePointManager.SecurityProtocol = SecurityProtocolType.SystemDefault;
            using (var client = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false }))
            {
                client.Timeout = TimeSpan.FromSeconds(8);
                client.DefaultRequestHeaders.UserAgent.ParseAdd("OCS-AI-Answerer/" + CurrentVersion.ToString(3));
                try
                {
                    string body = await client.GetStringAsync("https://api.github.com/repos/" + repository + "/releases/latest");
                    string tag = JsonObject.Required<string>(JsonObject.Parse(body), "tag_name");
                    Version latest;
                    if (!Version.TryParse(tag.TrimStart('v'), out latest) || latest.Build < 0) throw new InvalidDataException();
                    Text("UpdateStatus", latest > CurrentVersion ? "发现新版本 " + tag + "，请前往 GitHub 下载。" : "当前已是最新正式版。");
                }
                catch (Exception ex)
                {
                    if (!(ex is HttpRequestException || ex is TaskCanceledException || ex is InvalidDataException || ex is ArgumentException || ex is InvalidOperationException)) throw;
                    Text("UpdateStatus", "暂时无法获取正式版信息，请检查网络或直接查看 GitHub Releases。");
                }
            }
        }

        private void Open(string url)
        {
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
            catch (Win32Exception) { Feedback("无法打开浏览器，请手动访问：" + url, true); }
        }

        private static string RunCommand { get { return "\"" + Assembly.Location + "\" --tray"; } }

        private void ReadAutoStart()
        {
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(RunPath))
                    autoStart.IsChecked = key != null && string.Equals(key.GetValue(AppName) as string, RunCommand, StringComparison.OrdinalIgnoreCase);
            }
            catch (Exception ex)
            {
                if (!(ex is IOException || ex is UnauthorizedAccessException || ex is SecurityException)) throw;
                autoStart.IsEnabled = false;
                autoStart.Content = "无法读取 Windows 启动设置";
            }
        }

        private void SetAutoStart()
        {
            try
            {
                using (var key = Registry.CurrentUser.CreateSubKey(RunPath))
                {
                    if (autoStart.IsChecked == true) key.SetValue(AppName, RunCommand);
                    else if (string.Equals(key.GetValue(AppName) as string, RunCommand, StringComparison.OrdinalIgnoreCase))
                        key.DeleteValue(AppName, false);
                }
                Feedback(autoStart.IsChecked == true ? "已启用登录后启动。移动便携版后请重新勾选。" : "已取消登录后启动。");
            }
            catch (Exception ex)
            {
                if (!(ex is IOException || ex is UnauthorizedAccessException || ex is SecurityException)) throw;
                ReadAutoStart();
                Feedback("无法更改 Windows 启动设置，请检查当前账户权限。", true);
            }
        }

        private Forms.NotifyIcon CreateTray()
        {
            var icon = System.Drawing.Icon.ExtractAssociatedIcon(Assembly.Location);
            Window.Icon = Imaging.CreateBitmapSourceFromHIcon(icon.Handle, Int32Rect.Empty, System.Windows.Media.Imaging.BitmapSizeOptions.FromEmptyOptions());
            Get<Image>("BrandIcon").Source = Window.Icon;
            var menu = new Forms.ContextMenuStrip();
            menu.Items.Add("打开主窗口", null, (s, e) => Restore());
            menu.Items.Add("退出并停止服务", null, (s, e) => Window.Close());
            var result = new Forms.NotifyIcon { Visible = true, Icon = icon, Text = AppName, ContextMenuStrip = menu };
            result.DoubleClick += (s, e) => Restore();
            return result;
        }

        internal void Restore()
        {
            if (closing) return;
            startHidden = false;
            Window.Show();
            if (Window.WindowState == WindowState.Minimized) Window.WindowState = WindowState.Normal;
            Window.Activate();
            Poll(null, EventArgs.Empty);
        }

        private void Close(object sender, CancelEventArgs e)
        {
            closing = true;
            timer.Stop();
            tray.Visible = false;
            tray.ContextMenuStrip.Dispose();
            tray.Icon.Dispose();
            tray.Dispose();
            companion.Close();
            if (verifier != null) verifier.Close();
        }
    }
}

// QSmith Studio native Windows desktop host.
// Compiled with the .NET Framework 4.8 C# 5 compiler (csc.exe) as a x64
// WinForms + WebView2 winexe.  Keep this file C# 5 compatible: no string
// interpolation, null-conditional operators, expression-bodied members,
// nameof(), pattern matching or other newer language features.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32.SafeHandles;

namespace QSmithStudio.DesktopHost
{
    internal sealed class HostError : Exception
    {
        public HostError(string message) : base(message) { }
    }

    // ---------------------------------------------------------------------
    // Host log: controlled stages, error codes and paths only. Never write
    // tokens, page content, question text or full command lines.
    // ---------------------------------------------------------------------
    internal static class HostLog
    {
        private static readonly object SyncRoot = new object();
        private static string _logPath = "";

        public static string LogPath
        {
            get { return _logPath; }
        }

        public static void Configure(string root)
        {
            try
            {
                string stateDir = Path.Combine(root, ".system_generated");
                Directory.CreateDirectory(stateDir);
                _logPath = Path.Combine(stateDir, "desktop-host.log");
            }
            catch
            {
                _logPath = "";
            }
        }

        private static string Clean(string value)
        {
            if (string.IsNullOrEmpty(value)) return "";
            StringBuilder builder = new StringBuilder();
            int limit = value.Length < 400 ? value.Length : 400;
            for (int i = 0; i < limit; i++)
            {
                char c = value[i];
                if (c == '\r' || c == '\n' || c == '\t')
                {
                    builder.Append(' ');
                }
                else if (!char.IsControl(c))
                {
                    builder.Append(c);
                }
            }
            return builder.ToString();
        }

        public static void Write(string stage, string code, string detail)
        {
            if (string.IsNullOrEmpty(_logPath)) return;
            try
            {
                string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture)
                    + " stage=" + Clean(stage) + " code=" + Clean(code);
                string safeDetail = Clean(detail);
                if (safeDetail.Length > 0)
                {
                    line += " detail=" + safeDetail;
                }
                lock (SyncRoot)
                {
                    File.AppendAllText(_logPath, line + "\r\n", new UTF8Encoding(false));
                }
            }
            catch
            {
                // Logging must never crash the host.
            }
        }

        public static void WriteException(string stage, string code, Exception exception)
        {
            if (exception == null)
            {
                Write(stage, code, "exception");
                return;
            }
            Write(stage, code, exception.GetType().Name + ": " + exception.Message);
        }
    }

    // ---------------------------------------------------------------------
    // Native interop: Job Object, CREATE_SUSPENDED sidecar, pipes, input.
    // ---------------------------------------------------------------------
    internal static class NativeMethods
    {
        public const uint CREATE_SUSPENDED = 0x00000004;
        public const uint CREATE_NO_WINDOW = 0x08000000;
        public const uint STARTF_USESHOWWINDOW = 0x00000001;
        public const uint STARTF_USESTDHANDLES = 0x00000100;
        public const uint HANDLE_FLAG_INHERIT = 0x00000001;
        public const uint JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800;
        public const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;
        public const int JobObjectExtendedLimitInformation = 9;
        public const uint WAIT_OBJECT_0 = 0x00000000;
        public const uint WAIT_TIMEOUT = 0x00000102;
        public const uint INFINITE = 0xFFFFFFFF;

        [StructLayout(LayoutKind.Sequential)]
        public struct SECURITY_ATTRIBUTES
        {
            public int nLength;
            public IntPtr lpSecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)]
            public bool bInheritHandle;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public int dwProcessId;
            public int dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool CreateProcessW(
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFO lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool SetInformationJobObject(
            IntPtr hJob,
            int infoClass,
            ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION info,
            uint length);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool TerminateJobObject(IntPtr hJob, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool TerminateProcess(IntPtr hProcess, uint exitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CreatePipe(
            out IntPtr hReadPipe,
            out IntPtr hWritePipe,
            ref SECURITY_ATTRIBUTES lpPipeAttributes,
            uint nSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool SetHandleInformation(IntPtr hObject, uint dwMask, uint dwFlags);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint ResumeThread(IntPtr hThread);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CloseHandle(IntPtr hObject);

        [DllImport("user32.dll")]
        public static extern short GetAsyncKeyState(int vKey);

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        public static bool IsKeyDown(int virtualKey)
        {
            return (GetAsyncKeyState(virtualKey) & 0x8000) != 0;
        }
    }

    internal sealed class JobObject : IDisposable
    {
        private IntPtr _handle;

        public JobObject()
        {
            _handle = NativeMethods.CreateJobObject(IntPtr.Zero, null);
            if (_handle == IntPtr.Zero)
            {
                throw new HostError("无法创建 Job Object（错误码 " + Marshal.GetLastWin32Error() + "）。");
            }
            NativeMethods.JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new NativeMethods.JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = NativeMethods.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | NativeMethods.JOB_OBJECT_LIMIT_BREAKAWAY_OK;
            uint size = (uint)Marshal.SizeOf(typeof(NativeMethods.JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            if (!NativeMethods.SetInformationJobObject(_handle, NativeMethods.JobObjectExtendedLimitInformation, ref info, size))
            {
                int error = Marshal.GetLastWin32Error();
                NativeMethods.CloseHandle(_handle);
                _handle = IntPtr.Zero;
                throw new HostError("无法配置 Job Object（错误码 " + error + "）。");
            }
        }

        public bool IsValid
        {
            get { return _handle != IntPtr.Zero; }
        }

        public bool Assign(IntPtr processHandle)
        {
            if (_handle == IntPtr.Zero) return false;
            return NativeMethods.AssignProcessToJobObject(_handle, processHandle);
        }

        public void Terminate()
        {
            if (_handle != IntPtr.Zero)
            {
                NativeMethods.TerminateJobObject(_handle, 1);
            }
        }

        public void Dispose()
        {
            if (_handle != IntPtr.Zero)
            {
                IntPtr handle = _handle;
                _handle = IntPtr.Zero;
                NativeMethods.CloseHandle(handle);
            }
        }
    }

    internal static class JsonUtil
    {
        private static readonly JavaScriptSerializer Serializer = CreateSerializer();

        private static JavaScriptSerializer CreateSerializer()
        {
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            serializer.MaxJsonLength = 16 * 1024 * 1024;
            serializer.RecursionLimit = 200;
            return serializer;
        }

        public static string Serialize(object value)
        {
            return Serializer.Serialize(value);
        }

        public static Dictionary<string, object> ParseObject(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            try
            {
                return Serializer.DeserializeObject(json) as Dictionary<string, object>;
            }
            catch
            {
                return null;
            }
        }

        public static string ParseJsonString(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            try
            {
                string value = Serializer.Deserialize<string>(json);
                if (value != null) return value;
            }
            catch
            {
            }
            string trimmed = json.Trim();
            if (trimmed.Length >= 2 && trimmed[0] == '"' && trimmed[trimmed.Length - 1] == '"')
            {
                try
                {
                    return Serializer.Deserialize<string>(trimmed);
                }
                catch
                {
                }
            }
            return null;
        }

        public static string GetString(Dictionary<string, object> obj, string key, string fallback)
        {
            if (obj == null) return fallback;
            object value;
            if (!obj.TryGetValue(key, out value) || value == null) return fallback;
            string text = value as string;
            if (text != null) return text;
            return Convert.ToString(value, CultureInfo.InvariantCulture);
        }

        public static int GetInt(Dictionary<string, object> obj, string key, int fallback)
        {
            if (obj == null) return fallback;
            object value;
            if (!obj.TryGetValue(key, out value) || value == null) return fallback;
            try
            {
                if (value is int) return (int)value;
                if (value is long) return (int)(long)value;
                return Convert.ToInt32(value, CultureInfo.InvariantCulture);
            }
            catch
            {
                return fallback;
            }
        }

        public static bool GetBool(Dictionary<string, object> obj, string key, bool fallback)
        {
            if (obj == null) return fallback;
            object value;
            if (!obj.TryGetValue(key, out value) || value == null) return fallback;
            try
            {
                if (value is bool) return (bool)value;
                return Convert.ToBoolean(value, CultureInfo.InvariantCulture);
            }
            catch
            {
                return fallback;
            }
        }

        public static Dictionary<string, object> GetObject(Dictionary<string, object> obj, string key)
        {
            if (obj == null) return null;
            object value;
            if (!obj.TryGetValue(key, out value)) return null;
            return value as Dictionary<string, object>;
        }

        public static object[] GetArray(Dictionary<string, object> obj, string key)
        {
            if (obj == null) return null;
            object value;
            if (!obj.TryGetValue(key, out value)) return null;
            return value as object[];
        }
    }

    // ---------------------------------------------------------------------
    // Desktop lock (.system_generated/desktop.lock + desktop-state.json).
    // The lock file is held with an exclusive Win32 handle for the lifetime
    // of the host; the state file records only PID/root/version metadata.
    // ---------------------------------------------------------------------
    internal sealed class DesktopLock : IDisposable
    {
        private FileStream _stream;
        private string _lockPath = "";
        private string _statePath = "";

        public bool TryAcquire(string root)
        {
            string stateDir = Path.Combine(root, ".system_generated");
            try
            {
                Directory.CreateDirectory(stateDir);
                _lockPath = Path.Combine(stateDir, "desktop.lock");
                _statePath = Path.Combine(stateDir, "desktop-state.json");
                _stream = new FileStream(_lockPath, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.None);
                Dictionary<string, object> state = new Dictionary<string, object>();
                state["pid"] = Process.GetCurrentProcess().Id;
                state["root"] = root;
                state["host_version"] = HostBuildInfo.HostVersion;
                state["ipc_protocol_version"] = HostBuildInfo.IpcProtocolVersion;
                WriteAtomic(_statePath, JsonUtil.Serialize(state));
                return true;
            }
            catch (IOException)
            {
                return false;
            }
            catch (UnauthorizedAccessException)
            {
                return false;
            }
        }

        private static void WriteAtomic(string path, string text)
        {
            string temporary = path + ".tmp";
            File.WriteAllText(temporary, text, new UTF8Encoding(false));
            if (File.Exists(path))
            {
                File.Replace(temporary, path, null);
            }
            else
            {
                File.Move(temporary, path);
            }
        }

        public void Dispose()
        {
            if (_stream != null)
            {
                try { _stream.Dispose(); } catch { }
                _stream = null;
            }
            try { if (_statePath.Length > 0 && File.Exists(_statePath)) File.Delete(_statePath); } catch { }
            try { if (_lockPath.Length > 0 && File.Exists(_lockPath)) File.Delete(_lockPath); } catch { }
        }
    }

    // ---------------------------------------------------------------------
    // Single instance: named mutex + activation event scoped by root hash.
    // ---------------------------------------------------------------------
    internal sealed class SingleInstance : IDisposable
    {
        private Mutex _mutex;
        private EventWaitHandle _activateEvent;
        private bool _createdNew;
        private string _activateName = "";

        public bool IsOwner
        {
            get { return _createdNew; }
        }

        public string MutexName
        {
            get { return _activateName.Length > 0 ? _activateName : ""; }
        }

        public static string HashScope(string root, bool dev)
        {
            string normalized = Path.GetFullPath(root).TrimEnd('\\', '/').ToLowerInvariant();
            if (dev) normalized += "|dev";
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(normalized));
                StringBuilder builder = new StringBuilder();
                for (int i = 0; i < 12 && i < hash.Length; i++)
                {
                    builder.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
                }
                return builder.ToString();
            }
        }

        public bool TryAcquire(string root, bool dev, out string mutexName)
        {
            string scope = HashScope(root, dev);
            mutexName = "Local\\QSmithStudio-" + scope;
            _activateName = "Local\\QSmithStudio-" + scope + "-activate";
            bool createdNew = false;
            try
            {
                _mutex = new Mutex(true, mutexName, out createdNew);
            }
            catch (UnauthorizedAccessException)
            {
                return false;
            }
            _createdNew = createdNew;
            if (createdNew)
            {
                try
                {
                    _activateEvent = new EventWaitHandle(false, EventResetMode.AutoReset, _activateName);
                }
                catch (Exception ex)
                {
                    HostLog.WriteException("single_instance", "event_create_failed", ex);
                }
            }
            return createdNew;
        }

        public void SignalExisting()
        {
            for (int attempt = 0; attempt < 10; attempt++)
            {
                try
                {
                    using (EventWaitHandle handle = EventWaitHandle.OpenExisting(_activateName))
                    {
                        handle.Set();
                        return;
                    }
                }
                catch (WaitHandleCannotBeOpenedException)
                {
                    Thread.Sleep(100);
                }
                catch (Exception ex)
                {
                    HostLog.WriteException("single_instance", "signal_failed", ex);
                    return;
                }
            }
        }

        public Thread StartActivationListener(Action onActivate)
        {
            if (!_createdNew || _activateEvent == null) return null;
            Thread thread = new Thread(delegate()
            {
                while (true)
                {
                    try
                    {
                        if (!_activateEvent.WaitOne()) break;
                        if (onActivate != null) onActivate();
                    }
                    catch (ObjectDisposedException)
                    {
                        break;
                    }
                    catch (Exception ex)
                    {
                        HostLog.WriteException("single_instance", "listener_failed", ex);
                        break;
                    }
                }
            });
            thread.IsBackground = true;
            thread.Name = "QSmithActivationListener";
            thread.Start();
            return thread;
        }

        public void Dispose()
        {
            if (_activateEvent != null)
            {
                try { _activateEvent.Dispose(); } catch { }
                _activateEvent = null;
            }
            if (_mutex != null)
            {
                try
                {
                    if (_createdNew)
                    {
                        _mutex.ReleaseMutex();
                    }
                }
                catch
                {
                }
                try { _mutex.Dispose(); } catch { }
                _mutex = null;
            }
        }
    }

    // ---------------------------------------------------------------------
    // Sidecar process: suspended launch into a Job Object, JSON line protocol
    // over stdin/stdout, stderr redirected to .system_generated/desktop.log.
    // ---------------------------------------------------------------------
    internal sealed class SidecarClient : IDisposable
    {
        private readonly string _root;
        private readonly string _pythonPath;
        private readonly string _scriptPath;
        private readonly string _stderrLogPath;
        private JobObject _job;
        private IntPtr _processHandle = IntPtr.Zero;
        private IntPtr _threadHandle = IntPtr.Zero;
        private int _processId;
        private int _exitCode = int.MinValue;
        private StreamWriter _stdinWriter;
        private StreamReader _stdoutReader;
        private Thread _readerThread;
        private Thread _waitThread;
        private readonly object _writeLock = new object();
        private bool _disposed;
        private bool _stdinClosed;
        private int _nextRequestId;
        private Action<Action> _dispatcher;
        private Action<Dictionary<string, object>> _onMessage;
        private Action<int> _onExit;
        private long _invalidLines;

        public SidecarClient(string root, string pythonPath)
        {
            _root = root;
            _pythonPath = pythonPath;
            _scriptPath = Path.Combine(root, "scripts", "desktop_service.py");
            _stderrLogPath = Path.Combine(root, ".system_generated", "desktop.log");
        }

        public int ProcessId
        {
            get { return _processId; }
        }

        public long InvalidProtocolLines
        {
            get { return Interlocked.Read(ref _invalidLines); }
        }

        public bool HasExited
        {
            get
            {
                if (_processHandle == IntPtr.Zero) return true;
                return NativeMethods.WaitForSingleObject(_processHandle, 0) == NativeMethods.WAIT_OBJECT_0;
            }
        }

        public int ExitCode
        {
            get { return _exitCode; }
        }

        public string ScriptPath
        {
            get { return _scriptPath; }
        }

        public static string QuoteArgument(string value)
        {
            if (value == null) return "\"\"";
            if (value.Length == 0) return "\"\"";
            bool needsQuotes = false;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c == ' ' || c == '\t' || c == '\n' || c == '\v' || c == '"')
                {
                    needsQuotes = true;
                    break;
                }
            }
            if (!needsQuotes) return value;
            StringBuilder builder = new StringBuilder();
            builder.Append('"');
            int backslashes = 0;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    builder.Append('\\', backslashes * 2 + 1);
                    builder.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        builder.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    builder.Append(c);
                }
            }
            if (backslashes > 0)
            {
                builder.Append('\\', backslashes * 2);
            }
            builder.Append('"');
            return builder.ToString();
        }

        public void Start(Action<Action> dispatcher, Action<Dictionary<string, object>> onMessage, Action<int> onExit)
        {
            if (!File.Exists(_scriptPath))
            {
                throw new HostError("缺少后台服务脚本 scripts/desktop_service.py。");
            }
            if (!File.Exists(_pythonPath))
            {
                throw new HostError("缺少可用的 Python 运行环境。");
            }
            _dispatcher = dispatcher;
            _onMessage = onMessage;
            _onExit = onExit;
            try
            {
                Directory.CreateDirectory(Path.Combine(_root, ".system_generated"));
            }
            catch (Exception ex)
            {
                throw new HostError("无法创建运行状态目录：" + ex.GetType().Name);
            }

            _job = new JobObject();

            NativeMethods.SECURITY_ATTRIBUTES security = new NativeMethods.SECURITY_ATTRIBUTES();
            security.nLength = Marshal.SizeOf(typeof(NativeMethods.SECURITY_ATTRIBUTES));
            security.bInheritHandle = true;
            security.lpSecurityDescriptor = IntPtr.Zero;

            IntPtr stdinRead = IntPtr.Zero;
            IntPtr stdinWrite = IntPtr.Zero;
            IntPtr stdoutRead = IntPtr.Zero;
            IntPtr stdoutWrite = IntPtr.Zero;
            IntPtr logHandle = IntPtr.Zero;
            FileStream logStream = null;
            try
            {
                if (!NativeMethods.CreatePipe(out stdinRead, out stdinWrite, ref security, 0))
                {
                    throw new HostError("无法创建标准输入管道（错误码 " + Marshal.GetLastWin32Error() + "）。");
                }
                if (!NativeMethods.CreatePipe(out stdoutRead, out stdoutWrite, ref security, 0))
                {
                    throw new HostError("无法创建标准输出管道（错误码 " + Marshal.GetLastWin32Error() + "）。");
                }
                if (!NativeMethods.SetHandleInformation(stdinWrite, NativeMethods.HANDLE_FLAG_INHERIT, 0) ||
                    !NativeMethods.SetHandleInformation(stdoutRead, NativeMethods.HANDLE_FLAG_INHERIT, 0))
                {
                    throw new HostError("无法设置管道继承标志（错误码 " + Marshal.GetLastWin32Error() + "）。");
                }
                logStream = new FileStream(_stderrLogPath, FileMode.Append, FileAccess.Write, FileShare.ReadWrite);
                logHandle = logStream.SafeFileHandle.DangerousGetHandle();
                if (!NativeMethods.SetHandleInformation(logHandle, NativeMethods.HANDLE_FLAG_INHERIT, NativeMethods.HANDLE_FLAG_INHERIT))
                {
                    throw new HostError("无法设置日志句柄继承标志（错误码 " + Marshal.GetLastWin32Error() + "）。");
                }

                StringBuilder commandLine = new StringBuilder();
                commandLine.Append(QuoteArgument(_pythonPath));
                commandLine.Append(" -u ");
                commandLine.Append(QuoteArgument(_scriptPath));
                commandLine.Append(" --root ");
                commandLine.Append(QuoteArgument(_root));

                NativeMethods.STARTUPINFO startup = new NativeMethods.STARTUPINFO();
                startup.cb = Marshal.SizeOf(typeof(NativeMethods.STARTUPINFO));
                startup.dwFlags = (int)(NativeMethods.STARTF_USESHOWWINDOW | NativeMethods.STARTF_USESTDHANDLES);
                startup.wShowWindow = 0;
                startup.hStdInput = stdinRead;
                startup.hStdOutput = stdoutWrite;
                startup.hStdError = logHandle;

                NativeMethods.PROCESS_INFORMATION processInfo;
                bool created = NativeMethods.CreateProcessW(
                    _pythonPath,
                    commandLine,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    true,
                    NativeMethods.CREATE_SUSPENDED | NativeMethods.CREATE_NO_WINDOW,
                    IntPtr.Zero,
                    _root,
                    ref startup,
                    out processInfo);
                if (!created)
                {
                    throw new HostError("无法启动后台服务进程（错误码 " + Marshal.GetLastWin32Error() + "）。");
                }
                _processHandle = processInfo.hProcess;
                _threadHandle = processInfo.hThread;
                _processId = processInfo.dwProcessId;
                HostLog.Write("sidecar", "spawned", "pid=" + _processId.ToString(CultureInfo.InvariantCulture));

                // Child ends are now inherited by the child; close them in the parent.
                CloseIfValid(ref stdinRead);
                CloseIfValid(ref stdoutWrite);
                if (logStream != null)
                {
                    try { logStream.Dispose(); } catch { }
                    logStream = null;
                    logHandle = IntPtr.Zero;
                }

                bool assigned = _job.Assign(_processHandle);
                if (!assigned)
                {
                    HostLog.Write("sidecar", "job_assign_failed", "win32=" + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                }
                else
                {
                    HostLog.Write("sidecar", "job_assigned", null);
                }
                uint resumeResult = NativeMethods.ResumeThread(_threadHandle);
                if (resumeResult == 0xFFFFFFFF)
                {
                    HostLog.Write("sidecar", "resume_failed", "win32=" + Marshal.GetLastWin32Error().ToString(CultureInfo.InvariantCulture));
                }
                CloseIfValid(ref _threadHandle);

                FileStream inputStream = new FileStream(new SafeFileHandle(stdinWrite, true), FileAccess.Write, 4096, false);
                stdinWrite = IntPtr.Zero;
                _stdinWriter = new StreamWriter(inputStream, new UTF8Encoding(false));
                _stdinWriter.AutoFlush = true;
                _stdinWriter.NewLine = "\n";

                FileStream outputStream = new FileStream(new SafeFileHandle(stdoutRead, true), FileAccess.Read, 4096, false);
                stdoutRead = IntPtr.Zero;
                _stdoutReader = new StreamReader(outputStream, new UTF8Encoding(false));

                _readerThread = new Thread(ReaderLoop);
                _readerThread.IsBackground = true;
                _readerThread.Name = "QSmithSidecarStdout";
                _readerThread.Start();

                _waitThread = new Thread(WaitLoop);
                _waitThread.IsBackground = true;
                _waitThread.Name = "QSmithSidecarWait";
                _waitThread.Start();
            }
            catch
            {
                CloseIfValid(ref stdinRead);
                CloseIfValid(ref stdinWrite);
                CloseIfValid(ref stdoutRead);
                CloseIfValid(ref stdoutWrite);
                if (logStream != null)
                {
                    try { logStream.Dispose(); } catch { }
                }
                Dispose();
                throw;
            }
        }

        private static void CloseIfValid(ref IntPtr handle)
        {
            if (handle != IntPtr.Zero)
            {
                NativeMethods.CloseHandle(handle);
                handle = IntPtr.Zero;
            }
        }

        private void ReaderLoop()
        {
            try
            {
                while (true)
                {
                    string line = _stdoutReader.ReadLine();
                    if (line == null) break;
                    if (line.Length == 0) continue;
                    Dictionary<string, object> message = JsonUtil.ParseObject(line);
                    if (message == null)
                    {
                        Interlocked.Increment(ref _invalidLines);
                        HostLog.Write("sidecar", "protocol_invalid", "length=" + line.Length.ToString(CultureInfo.InvariantCulture));
                        continue;
                    }
                    Dispatch(delegate { if (_onMessage != null) _onMessage(message); });
                }
            }
            catch (Exception ex)
            {
                if (!_disposed)
                {
                    HostLog.WriteException("sidecar", "stdout_read", ex);
                }
            }
        }

        private void WaitLoop()
        {
            IntPtr handle = _processHandle;
            if (handle == IntPtr.Zero) return;
            NativeMethods.WaitForSingleObject(handle, NativeMethods.INFINITE);
            uint code = 0;
            NativeMethods.GetExitCodeProcess(handle, out code);
            _exitCode = unchecked((int)code);
            try
            {
                if (_readerThread != null) _readerThread.Join(2000);
            }
            catch
            {
            }
            HostLog.Write("sidecar", "exited", "code=" + _exitCode.ToString(CultureInfo.InvariantCulture));
            int finalCode = _exitCode;
            Dispatch(delegate { if (_onExit != null) _onExit(finalCode); });
        }

        private void Dispatch(Action action)
        {
            if (_dispatcher != null)
            {
                try
                {
                    _dispatcher(action);
                    return;
                }
                catch
                {
                }
            }
            try
            {
                action();
            }
            catch (Exception ex)
            {
                HostLog.WriteException("sidecar", "dispatch", ex);
            }
        }

        public string SendRequest(string type, Dictionary<string, object> payload)
        {
            if (_disposed || _stdinClosed || _stdinWriter == null) return null;
            string id;
            lock (_writeLock)
            {
                _nextRequestId++;
                id = "req-" + _nextRequestId.ToString(CultureInfo.InvariantCulture);
                Dictionary<string, object> message = new Dictionary<string, object>();
                message["v"] = HostBuildInfo.IpcProtocolVersion;
                message["id"] = id;
                message["type"] = type;
                message["payload"] = payload ?? new Dictionary<string, object>();
                try
                {
                    _stdinWriter.WriteLine(JsonUtil.Serialize(message));
                    _stdinWriter.Flush();
                }
                catch (Exception ex)
                {
                    HostLog.WriteException("sidecar", "write_failed", ex);
                    return null;
                }
            }
            HostLog.Write("sidecar", "request_sent", "type=" + type);
            return id;
        }

        public void CloseStdin()
        {
            lock (_writeLock)
            {
                _stdinClosed = true;
                if (_stdinWriter != null)
                {
                    try { _stdinWriter.Dispose(); } catch { }
                    _stdinWriter = null;
                }
            }
        }

        public void Terminate()
        {
            HostLog.Write("sidecar", "force_terminate", null);
            try
            {
                if (_job != null && _job.IsValid)
                {
                    _job.Terminate();
                }
            }
            catch (Exception ex)
            {
                HostLog.WriteException("sidecar", "job_terminate_failed", ex);
            }
            if (_processHandle != IntPtr.Zero && !HasExited)
            {
                try { NativeMethods.TerminateProcess(_processHandle, 1); } catch { }
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            CloseStdin();
            try
            {
                if (_stdoutReader != null) _stdoutReader.Dispose();
            }
            catch
            {
            }
            _stdoutReader = null;
            CloseIfValid(ref _threadHandle);
            CloseIfValid(ref _processHandle);
            if (_job != null)
            {
                try { _job.Dispose(); } catch { }
                _job = null;
            }
        }
    }

    // ---------------------------------------------------------------------
    // Native dialogs (custom buttons where labels matter).
    // ---------------------------------------------------------------------
    internal static class NativeDialogs
    {
        public static bool ShowChoice(Form owner, string title, string message, string yesText, string noText, bool defaultYes, bool warning)
        {
            using (Form dialog = new Form())
            {
                dialog.Text = title;
                dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
                dialog.StartPosition = FormStartPosition.CenterParent;
                dialog.MinimizeBox = false;
                dialog.MaximizeBox = false;
                dialog.ShowInTaskbar = false;
                dialog.TopMost = false;
                dialog.Font = SystemFonts.MessageBoxFont;
                dialog.ClientSize = new Size(560, 240);
                dialog.MinimumSize = new Size(420, 200);

                Label label = new Label();
                label.Text = message;
                label.AutoSize = false;
                label.Location = new Point(20, 18);
                label.Size = new Size(520, 150);
                label.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
                label.UseMnemonic = false;
                dialog.Controls.Add(label);

                Button yesButton = new Button();
                yesButton.Text = yesText;
                yesButton.Size = new Size(150, 34);
                yesButton.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
                yesButton.Location = new Point(dialog.ClientSize.Width - 20 - yesButton.Width, dialog.ClientSize.Height - 20 - yesButton.Height);
                yesButton.Click += delegate { dialog.DialogResult = DialogResult.OK; };
                dialog.Controls.Add(yesButton);

                Button noButton = new Button();
                noButton.Text = noText;
                noButton.Size = new Size(150, 34);
                noButton.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
                noButton.Location = new Point(yesButton.Left - 12 - noButton.Width, yesButton.Top);
                noButton.Click += delegate { dialog.DialogResult = DialogResult.Cancel; };
                dialog.Controls.Add(noButton);

                dialog.AcceptButton = defaultYes ? yesButton : noButton;
                dialog.CancelButton = noButton;
                dialog.Shown += delegate
                {
                    if (defaultYes) yesButton.Focus(); else noButton.Focus();
                };
                DialogResult result = owner != null && owner.IsHandleCreated ? dialog.ShowDialog(owner) : dialog.ShowDialog();
                return result == DialogResult.OK;
            }
        }

        public static void ShowMessage(Form owner, string title, string message, bool error)
        {
            if (owner != null)
            {
                MessageBox.Show(owner, message, title, MessageBoxButtons.OK, error ? MessageBoxIcon.Error : MessageBoxIcon.Information);
            }
            else
            {
                MessageBox.Show(message, title, MessageBoxButtons.OK, error ? MessageBoxIcon.Error : MessageBoxIcon.Information);
            }
        }

        public static bool AskErrorActions(Form owner, string title, string message, string logPath, string primaryText, string secondaryText)
        {
            string full = message + "\n\n日志：" + logPath;
            using (Form dialog = new Form())
            {
                dialog.Text = title;
                dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
                dialog.StartPosition = FormStartPosition.CenterParent;
                dialog.MinimizeBox = false;
                dialog.MaximizeBox = false;
                dialog.ShowInTaskbar = false;
                dialog.Font = SystemFonts.MessageBoxFont;
                dialog.ClientSize = new Size(600, 270);
                dialog.MinimumSize = new Size(460, 220);

                Label label = new Label();
                label.Text = full;
                label.AutoSize = false;
                label.Location = new Point(20, 18);
                label.Size = new Size(560, 180);
                label.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
                label.UseMnemonic = false;
                dialog.Controls.Add(label);

                Button primary = new Button();
                primary.Text = primaryText;
                primary.Size = new Size(150, 34);
                primary.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
                primary.Location = new Point(dialog.ClientSize.Width - 20 - primary.Width, dialog.ClientSize.Height - 20 - primary.Height);
                primary.Click += delegate { dialog.DialogResult = DialogResult.OK; };
                dialog.Controls.Add(primary);

                Button secondary = new Button();
                secondary.Text = secondaryText;
                secondary.Size = new Size(150, 34);
                secondary.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
                secondary.Location = new Point(primary.Left - 12 - secondary.Width, primary.Top);
                secondary.Click += delegate { dialog.DialogResult = DialogResult.Cancel; };
                dialog.Controls.Add(secondary);

                dialog.AcceptButton = primary;
                dialog.CancelButton = secondary;
                DialogResult result = owner != null && owner.IsHandleCreated ? dialog.ShowDialog(owner) : dialog.ShowDialog();
                return result == DialogResult.OK;
            }
        }
    }

    // ---------------------------------------------------------------------
    // Options
    // ---------------------------------------------------------------------
    internal sealed class HostOptions
    {
        public string Root = "";
        public string DevUrl = "";
        public bool DevTools;
        public bool SmokeTest;
        public bool SelfTest;
        public string SmokeReport = "";
        public string PythonOverride = "";
        public string ParseError = "";
        public string RawArguments = "";

        public static HostOptions Parse(string[] args)
        {
            HostOptions options = new HostOptions();
            List<string> raw = new List<string>();
            for (int i = 0; i < args.Length; i++)
            {
                string arg = args[i] ?? "";
                raw.Add(arg);
                if (arg == "--root" || arg == "--dev-url" || arg == "--smoke-report" || arg == "--python")
                {
                    if (i + 1 >= args.Length)
                    {
                        options.ParseError = "参数缺少取值：" + arg;
                        break;
                    }
                    string value = args[++i] ?? "";
                    raw.Add(value);
                    if (arg == "--root") options.Root = value;
                    else if (arg == "--dev-url") options.DevUrl = value;
                    else if (arg == "--smoke-report") options.SmokeReport = value;
                    else if (arg == "--python") options.PythonOverride = value;
                }
                else if (arg == "--devtools") options.DevTools = true;
                else if (arg == "--smoke-test") options.SmokeTest = true;
                else if (arg == "--self-test") options.SelfTest = true;
                else if (arg == "--help" || arg == "/?")
                {
                    options.ParseError = "__help__";
                }
                else
                {
                    options.ParseError = "未知参数：" + arg;
                    break;
                }
            }
            StringBuilder builder = new StringBuilder();
            for (int i = 0; i < raw.Count; i++)
            {
                if (i > 0) builder.Append(' ');
                builder.Append(SidecarClient.QuoteArgument(raw[i]));
            }
            options.RawArguments = builder.ToString();
            return options;
        }
    }

    // ---------------------------------------------------------------------
    // Popup window (controlled same-environment WebView2 for PDF/blob/etc.)
    // ---------------------------------------------------------------------
    internal sealed class PopupWindow : Form
    {
        public WebView2 View;

        public PopupWindow(Icon icon)
        {
            Text = HostBuildInfo.ProductName;
            Icon = icon;
            Size = new Size(1040, 820);
            MinimumSize = new Size(640, 480);
            StartPosition = FormStartPosition.CenterParent;
            BackColor = Color.FromArgb(15, 23, 42);
            View = new WebView2();
            View.Dock = DockStyle.Fill;
            View.DefaultBackgroundColor = Color.FromArgb(15, 23, 42);
            View.AllowExternalDrop = true;
            Controls.Add(View);
            FormClosed += delegate
            {
                try
                {
                    if (View != null)
                    {
                        View.Dispose();
                        View = null;
                    }
                }
                catch
                {
                }
            };
        }
    }

    // ---------------------------------------------------------------------
    // Message filter: block refresh/back/forward shortcuts and mouse side
    // buttons before WebView2 can navigate away or bypass close protection.
    // ---------------------------------------------------------------------
    internal sealed class HostMessageFilter : IMessageFilter
    {
        private readonly bool _devTools;

        public HostMessageFilter(bool devTools)
        {
            _devTools = devTools;
        }

        public bool PreFilterMessage(ref Message m)
        {
            int message = m.Msg;
            if (message == 0x020B || message == 0x020C)
            {
                // WM_XBUTTONDOWN / WM_XBUTTONUP: browser back/forward buttons.
                return true;
            }
            if (message == 0x0221)
            {
                // WM_APPCOMMAND: browser back/forward/refresh/home/search/stop.
                long lParam = m.LParam.ToInt64();
                int command = (int)((lParam >> 16) & 0x3FFF);
                if (command >= 1 && command <= 7) return true;
                return false;
            }
            if (message == 0x0100 || message == 0x0104)
            {
                int virtualKey = m.WParam.ToInt32() & 0xFFFF;
                if (ShouldBlockKey(virtualKey)) return true;
            }
            return false;
        }

        private bool ShouldBlockKey(int virtualKey)
        {
            bool control = NativeMethods.IsKeyDown(0x11);
            bool alt = NativeMethods.IsKeyDown(0x12);
            if (virtualKey == 0x74) return true;               // F5
            if (virtualKey == 0x7B) return !_devTools;         // F12
            if (virtualKey == 0x52 && control) return true;    // Ctrl+R / Ctrl+Shift+R
            if (virtualKey == 0x25 && alt) return true;        // Alt+Left
            if (virtualKey == 0x27 && alt) return true;        // Alt+Right
            if (virtualKey == 0x08 && alt) return true;        // Alt+Backspace
            if (virtualKey == 0x24 && alt) return true;        // Alt+Home
            return false;
        }
    }

    // ---------------------------------------------------------------------
    // Page close state query result
    // ---------------------------------------------------------------------
    internal sealed class PageCloseQuery
    {
        public bool TimedOut;
        public bool Available;
        public Dictionary<string, object> State;
    }

    internal sealed class MainForm : Form
    {
        private enum CloseState
        {
            Idle,
            Closing,
            Querying,
            Confirming,
            Stopping,
            WaitingExit,
            UpdateHandoff,
            Done
        }

        private readonly HostOptions _options;
        private readonly string _root;
        private readonly DesktopLock _desktopLock;
        private readonly SingleInstance _singleInstance;
        private readonly Icon _appIcon;
        private readonly List<Form> _popups = new List<Form>();

        private Panel _loadingPanel;
        private Label _loadingLabel;
        private WebView2 _webView;
        private CoreWebView2Environment _environment;
        private bool _webViewInitialized;
        private bool _webViewAvailable = true;
        private bool _pageLoaded;
        private bool _devMode;
        private string _originPrefix = "";
        private string _baseUrl = "";
        private int _port;
        private string _mode = "";
        private string _serviceVersion = "";
        private string _launchId = "";
        private bool _externalPrompted;
        private bool _externalCancelPending;
        private bool _updateHandoff;
        private bool _allowClose;
        private bool _restartRequested;
        private bool _skipPageQuery;
        private bool _processFailedDialogOpen;
        private bool _suspendedHint;

        private SidecarClient _sidecar;
        private CloseState _closeState = CloseState.Idle;
        private TaskCompletionSource<string> _shutdownWaiter;
        private TaskCompletionSource<Dictionary<string, object>> _flushWaiter;
        private string _flushRequestId = "";
        private int _flushCounter;
        private HostMessageFilter _messageFilter;
        private bool _closeInProgress;

        public MainForm(HostOptions options, string root, SingleInstance singleInstance, DesktopLock desktopLock)
        {
            _options = options;
            _root = root;
            _singleInstance = singleInstance;
            _desktopLock = desktopLock;
            _appIcon = LoadAppIcon();

            Text = HostBuildInfo.ProductName;
            Icon = _appIcon;
            ClientSize = new Size(1280, 820);
            MinimumSize = new Size(960, 640);
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(15, 23, 42);
            ForeColor = Color.FromArgb(226, 232, 240);
            DoubleBuffered = true;

            _loadingPanel = new Panel();
            _loadingPanel.Dock = DockStyle.Fill;
            _loadingPanel.BackColor = Color.FromArgb(15, 23, 42);
            _loadingLabel = new Label();
            _loadingLabel.Dock = DockStyle.Fill;
            _loadingLabel.TextAlign = ContentAlignment.MiddleCenter;
            _loadingLabel.Font = new Font("Microsoft YaHei UI", 14F, FontStyle.Regular, GraphicsUnit.Point);
            _loadingLabel.ForeColor = Color.FromArgb(226, 232, 240);
            _loadingLabel.BackColor = Color.FromArgb(15, 23, 42);
            _loadingLabel.Text = "正在启动 QSmith Studio…";
            _loadingPanel.Controls.Add(_loadingLabel);
            Controls.Add(_loadingPanel);

            FormClosing += OnFormClosing;
            FormClosed += OnFormClosed;
            Shown += OnShown;
            Resize += OnFormResize;
        }

        private static Icon LoadAppIcon()
        {
            try
            {
                Icon icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (icon != null) return icon;
            }
            catch
            {
            }
            return SystemIcons.Application;
        }

        public void RestoreAndFocus()
        {
            try
            {
                if (IsDisposed) return;
                if (WindowState == FormWindowState.Minimized)
                {
                    WindowState = FormWindowState.Normal;
                }
                Show();
                Activate();
                BringToFront();
                if (IsHandleCreated)
                {
                    NativeMethods.SetForegroundWindow(Handle);
                }
            }
            catch
            {
            }
        }

        private void RunOnUi(Action action)
        {
            if (IsDisposed || !IsHandleCreated)
            {
                return;
            }
            if (InvokeRequired)
            {
                try
                {
                    BeginInvoke(action);
                }
                catch (InvalidOperationException)
                {
                }
            }
            else
            {
                action();
            }
        }

        private void SetLoading(string text)
        {
            try
            {
                if (_loadingLabel != null) _loadingLabel.Text = text;
            }
            catch
            {
            }
        }

        private void HideLoading()
        {
            try
            {
                if (_loadingPanel != null && _loadingPanel.Visible)
                {
                    _loadingPanel.Visible = false;
                }
            }
            catch
            {
            }
        }

        // ---------------------------------------------------------------
        // Startup
        // ---------------------------------------------------------------
        private async void OnShown(object sender, EventArgs e)
        {
            try
            {
                _messageFilter = new HostMessageFilter(HostBuildInfo.DevBuild && _options.DevTools);
                Application.AddMessageFilter(_messageFilter);
                if (_singleInstance != null)
                {
                    _singleInstance.StartActivationListener(delegate
                    {
                        RunOnUi(delegate { RestoreAndFocus(); });
                    });
                }

                if (!string.IsNullOrEmpty(_options.DevUrl))
                {
                    _devMode = true;
                    HostLog.Write("startup", "dev_mode", "warning=dev-url");
                    if (!ConfigureDevUrl(_options.DevUrl))
                    {
                        ShowStartupErrorAndClose("启动失败", "开发地址无效：只允许本机回环 http(s) 地址并包含端口。", false);
                        return;
                    }
                    await InitializeWebViewAsync();
                    if (_devMode) NavigateToBaseUrl();
                    return;
                }

                await InitializeWebViewAsync();
                StartSidecar();
            }
            catch (Exception ex)
            {
                HostLog.WriteException("startup", "startup_exception", ex);
                ShowStartupErrorAndClose("启动失败", "无法启动 QSmith Studio 桌面窗口。\n原因：" + ex.GetType().Name, true);
            }
        }

        private bool ConfigureDevUrl(string url)
        {
            Uri uri;
            if (!Uri.TryCreate(url, UriKind.Absolute, out uri)) return false;
            string scheme = uri.Scheme.ToLowerInvariant();
            if (scheme != "http" && scheme != "https") return false;
            if (!string.IsNullOrEmpty(uri.UserInfo)) return false;
            string host = uri.Host.ToLowerInvariant();
            if (host != "127.0.0.1" && host != "localhost") return false;
            int port = uri.Port;
            if (port <= 0 || port > 65535) return false;
            _originPrefix = scheme + "://" + host + ":" + port.ToString(CultureInfo.InvariantCulture);
            _baseUrl = _originPrefix + "/";
            _port = port;
            _mode = "dev";
            return true;
        }

        private async Task InitializeWebViewAsync()
        {
            string userData = Path.Combine(_root, ".system_generated", "webview2");
            Directory.CreateDirectory(userData);
            _environment = await CoreWebView2Environment.CreateAsync(null, userData, null);

            _webView = new WebView2();
            _webView.Dock = DockStyle.Fill;
            _webView.DefaultBackgroundColor = Color.FromArgb(15, 23, 42);
            _webView.AllowExternalDrop = true;
            Controls.Add(_webView);

            if (_loadingPanel != null)
            {
                _loadingPanel.BringToFront();
            }

            await _webView.EnsureCoreWebView2Async(_environment);
            ConfigureWebView(_webView, _webView.CoreWebView2, false, this);
            _webViewInitialized = true;
            _webViewAvailable = true;
            _webView.CoreWebView2.Navigate("about:blank");
        }

        private void StartSidecar()
        {
            string python = ResolvePython(_root, _options.PythonOverride);
            if (string.IsNullOrEmpty(python))
            {
                ShowStartupErrorAndClose("启动失败", "未找到可用的 Python 运行环境（python\\python.exe 或 venv\\Scripts\\python.exe）。", false);
                return;
            }
            try
            {
                _sidecar = new SidecarClient(_root, python);
                _sidecar.Start(
                    delegate(Action action) { RunOnUi(action); },
                    delegate(Dictionary<string, object> message) { OnSidecarMessage(message); },
                    delegate(int code) { OnSidecarExited(code); });
            }
            catch (Exception ex)
            {
                HostLog.WriteException("startup", "sidecar_start_failed", ex);
                ShowStartupErrorAndClose("启动失败", "无法启动后台服务进程。\n原因：" + ex.GetType().Name, true);
                return;
            }
            SetLoading("正在启动 QSmith Studio 服务…");
        }

        internal static string ResolvePython(string root, string overridePath)
        {
            if (!string.IsNullOrEmpty(overridePath))
            {
                return File.Exists(overridePath) ? Path.GetFullPath(overridePath) : "";
            }
            string[] candidates = new string[]
            {
                Path.Combine(root, "python", "python.exe"),
                Path.Combine(root, "venv", "Scripts", "python.exe"),
                Path.Combine(root, "venv", "bin", "python")
            };
            for (int i = 0; i < candidates.Length; i++)
            {
                if (File.Exists(candidates[i])) return Path.GetFullPath(candidates[i]);
            }
            return "";
        }

        // ---------------------------------------------------------------
        // Sidecar protocol events
        // ---------------------------------------------------------------
        private void OnSidecarMessage(Dictionary<string, object> message)
        {
            string type = JsonUtil.GetString(message, "type", "");
            Dictionary<string, object> payload = JsonUtil.GetObject(message, "payload");
            if (payload == null) payload = new Dictionary<string, object>();
            HostLog.Write("protocol", "event", "type=" + type);
            if (type == "hello") HandleHello(payload);
            else if (type == "ready") HandleReady(payload);
            else if (type == "error") HandleError(payload);
            else if (type == "service_exited") HandleServiceExited(payload);
            else if (type == "updating") EnterUpdateHandoff();
            else if (type == "shutdown_complete") HandleShutdownComplete(payload);
            else if (type == "status") { }
        }

        private void HandleHello(Dictionary<string, object> payload)
        {
            int ipc = JsonUtil.GetInt(payload, "ipc_version", 0);
            if (ipc != HostBuildInfo.IpcProtocolVersion)
            {
                HostLog.Write("protocol", "ipc_incompatible", "sidecar=" + ipc.ToString(CultureInfo.InvariantCulture));
                NativeDialogs.ShowMessage(this, "版本不兼容",
                    "后台服务与桌面宿主的通信协议版本不兼容（宿主 v" + HostBuildInfo.IpcProtocolVersion.ToString(CultureInfo.InvariantCulture)
                    + "，后台服务 v" + ipc.ToString(CultureInfo.InvariantCulture) + "）。\n\n请重新下载完整安装包覆盖升级，或使用“启动题库系统.bat”以浏览器方式运行。\n\n日志：" + HostLog.LogPath,
                    true);
                CloseNow();
                return;
            }
            Dictionary<string, object> startPayload = new Dictionary<string, object>();
            startPayload["host_pid"] = Process.GetCurrentProcess().Id;
            if (_sidecar != null) _sidecar.SendRequest("start", startPayload);
        }

        private void HandleReady(Dictionary<string, object> payload)
        {
            int ipc = JsonUtil.GetInt(payload, "ipc_version", HostBuildInfo.IpcProtocolVersion);
            if (ipc != HostBuildInfo.IpcProtocolVersion)
            {
                HostLog.Write("protocol", "ipc_incompatible", "sidecar=" + ipc.ToString(CultureInfo.InvariantCulture));
                NativeDialogs.ShowMessage(this, "版本不兼容", "后台服务通信协议版本不兼容，无法继续启动。\n\n日志：" + HostLog.LogPath, true);
                CloseNow();
                return;
            }
            int port = JsonUtil.GetInt(payload, "port", 0);
            string mode = JsonUtil.GetString(payload, "mode", "");
            string serviceVersion = JsonUtil.GetString(payload, "service_version", "");
            string launchId = JsonUtil.GetString(payload, "launch_id", "");
            if (port <= 0 || port > 65535)
            {
                HostLog.Write("protocol", "invalid_port", null);
                ShowStartupErrorAndClose("启动失败", "后台服务返回了无效的端口。", true);
                return;
            }
            if (mode == "external" && !_externalPrompted)
            {
                _externalPrompted = true;
                _port = port;
                _launchId = launchId;
                _mode = mode;
                _serviceVersion = serviceVersion;
                HostLog.Write("ownership", "external_detected", "port=" + port.ToString(CultureInfo.InvariantCulture));
                bool takeover = NativeDialogs.ShowChoice(this, "检测到已有题库服务",
                    "检测到本目录已有由浏览器或批处理启动的题库服务（端口 " + port.ToString(CultureInfo.InvariantCulture) + "）。\n\n"
                    + "接管：在桌面窗口中打开该服务，关闭窗口时会优雅停止该服务，原浏览器会话将停止。\n"
                    + "取消：继续使用浏览器，不接管也不停止该服务。",
                    "接管并在桌面窗口打开", "取消（继续浏览器）", false, true);
                if (takeover)
                {
                    Dictionary<string, object> adopt = new Dictionary<string, object>();
                    adopt["host_pid"] = Process.GetCurrentProcess().Id;
                    adopt["takeover"] = true;
                    if (_sidecar != null) _sidecar.SendRequest("start", adopt);
                }
                else
                {
                    _externalCancelPending = true;
                    HostLog.Write("ownership", "external_declined", null);
                    Dictionary<string, object> shutdown = new Dictionary<string, object>();
                    shutdown["reason"] = "external_cancel";
                    if (_sidecar != null) _sidecar.SendRequest("shutdown", shutdown);
                }
                return;
            }
            if (mode == "external") return;

            _port = port;
            _mode = mode;
            _launchId = launchId;
            _serviceVersion = serviceVersion;
            _originPrefix = "http://127.0.0.1:" + port.ToString(CultureInfo.InvariantCulture);
            _baseUrl = _originPrefix + "/";
            if (!string.IsNullOrEmpty(serviceVersion) && serviceVersion != HostBuildInfo.HostVersion)
            {
                HostLog.Write("version", "mismatch", "host=" + HostBuildInfo.HostVersion + " service=" + serviceVersion);
            }
            HostLog.Write("service", "ready", "mode=" + mode + " port=" + port.ToString(CultureInfo.InvariantCulture));
            if (mode == "orphan")
            {
                NativeDialogs.ShowMessage(this, HostBuildInfo.ProductName,
                    "检测到上次桌面会话遗留的题库服务，已自动恢复接管。", false);
            }
            NavigateToBaseUrl();
        }

        private void HandleError(Dictionary<string, object> payload)
        {
            string code = JsonUtil.GetString(payload, "code", "unknown");
            string logPath = JsonUtil.GetString(payload, "log_path", HostLog.LogPath);
            HostLog.Write("protocol", "error", "code=" + code);
            if (code == "port_conflict")
            {
                int preferred = JsonUtil.GetInt(payload, "preferred", 8000);
                int proposed = JsonUtil.GetInt(payload, "proposed", 0);
                string warning = JsonUtil.GetString(payload, "warning", "");
                string portMessage = "端口 " + preferred.ToString(CultureInfo.InvariantCulture) + " 被其他应用占用，可改用端口 "
                    + proposed.ToString(CultureInfo.InvariantCulture) + "。\n\n"
                    + "草稿、选题篮和未保存的卷面信息仍保留在原地址 http://127.0.0.1:" + preferred.ToString(CultureInfo.InvariantCulture)
                    + "；换端口不会自动搬迁。\n";
                if (!string.IsNullOrEmpty(warning))
                {
                    portMessage += "\n" + warning + "\n";
                }
                portMessage += "\n是否切换端口并继续启动？";
                bool accept = NativeDialogs.ShowChoice(this, "端口被占用", portMessage, "切换端口", "取消启动", false, true);
                Dictionary<string, object> reply = new Dictionary<string, object>();
                reply["accept"] = accept;
                reply["port"] = proposed;
                if (_sidecar != null) _sidecar.SendRequest("confirm_port", reply);
                return;
            }
            if (code == "port_change_cancelled")
            {
                HostLog.Write("startup", "port_cancelled", null);
                CloseNow();
                return;
            }
            string message = JsonUtil.GetString(payload, "message", "");
            if (string.IsNullOrEmpty(message)) message = "后台服务启动失败（" + code + "）。";
            ShowStartupErrorAndClose("启动失败", message, true);
        }

        private void ShowStartupErrorAndClose(string title, string message, bool allowRestart)
        {
            bool restart = false;
            if (allowRestart)
            {
                restart = NativeDialogs.AskErrorActions(this, title, message, HostLog.LogPath, "重启应用", "退出");
            }
            else
            {
                NativeDialogs.ShowMessage(this, title, message + "\n\n日志：" + HostLog.LogPath, true);
            }
            _restartRequested = restart;
            CloseNow();
        }

        private void HandleServiceExited(Dictionary<string, object> payload)
        {
            int code = JsonUtil.GetInt(payload, "code", -1);
            string reason = JsonUtil.GetString(payload, "reason", "");
            HostLog.Write("service", "exited", "code=" + code.ToString(CultureInfo.InvariantCulture) + " reason=" + reason);
            if (_updateHandoff) return;
            if (_closeState == CloseState.Stopping || _closeState == CloseState.WaitingExit || _closeState == CloseState.Closing || _closeState == CloseState.Querying || _closeState == CloseState.Confirming)
            {
                return;
            }
            if (IsUpdatePending())
            {
                EnterUpdateHandoff();
                return;
            }
            bool restart = NativeDialogs.AskErrorActions(this, "后台服务已退出",
                "后台题库服务已意外退出（退出码 " + code.ToString(CultureInfo.InvariantCulture) + "）。\n\n可以重启应用，或退出并查看日志。",
                HostLog.LogPath, "重启应用", "退出");
            _restartRequested = restart;
            CloseNow();
        }

        private bool IsUpdatePending()
        {
            try
            {
                string updates = Path.Combine(_root, ".system_generated", "updates");
                string markerPath = Path.Combine(updates, "pending-restart.json");
                if (!File.Exists(markerPath)) return false;
                FileInfo markerInfo = new FileInfo(markerPath);
                if (markerInfo.Length <= 0 || markerInfo.Length > 8192) return false;
                Dictionary<string, object> marker = JsonUtil.ParseObject(
                    File.ReadAllText(markerPath, Encoding.UTF8));
                if (marker == null) return false;
                string mode = JsonUtil.GetString(marker, "source_mode", "");
                if (mode.Length == 0)
                {
                    mode = JsonUtil.GetBool(marker, "desktop", false) ? "desktop" : "browser";
                }
                if (mode != "desktop" && mode != "browser") return false;
                string readyPath = Path.Combine(updates, "updater-ready.json");
                if (!File.Exists(readyPath)) return false;
                FileInfo readyInfo = new FileInfo(readyPath);
                if (readyInfo.Length <= 0 || readyInfo.Length > 8192) return false;
                Dictionary<string, object> ready = JsonUtil.ParseObject(
                    File.ReadAllText(readyPath, Encoding.UTF8));
                if (ready == null) return false;
                int updaterPid = JsonUtil.GetInt(ready, "pid", 0);
                if (updaterPid <= 0) return false;
                try
                {
                    using (Process proc = Process.GetProcessById(updaterPid))
                    {
                        return !proc.HasExited;
                    }
                }
                catch
                {
                    return false;
                }
            }
            catch
            {
                return false;
            }
        }

        private void HandleShutdownComplete(Dictionary<string, object> payload)
        {
            bool ok = JsonUtil.GetBool(payload, "ok", false);
            int waited = JsonUtil.GetInt(payload, "waited_ms", 0);
            string error = JsonUtil.GetString(payload, "error", "");
            HostLog.Write("shutdown", "complete", "ok=" + (ok ? "true" : "false") + " waited_ms=" + waited.ToString(CultureInfo.InvariantCulture) + (error.Length > 0 ? " error=" + error : ""));
            if (_updateHandoff)
            {
                CloseNow();
                return;
            }
            if (_externalCancelPending)
            {
                CloseNow();
                return;
            }
            if (_shutdownWaiter != null)
            {
                if (ok)
                {
                    _shutdownWaiter.TrySetResult("ok");
                }
                else
                {
                    _shutdownWaiter.TrySetResult("failed:" + (error.Length > 0 ? error : "shutdown_failed"));
                }
            }
        }

        private void OnSidecarExited(int code)
        {
            HostLog.Write("sidecar", "exit_callback", "code=" + code.ToString(CultureInfo.InvariantCulture));
            if (_updateHandoff)
            {
                CloseNow();
                return;
            }
            if (_externalCancelPending)
            {
                CloseNow();
                return;
            }
            if (_shutdownWaiter != null)
            {
                _shutdownWaiter.TrySetResult("exited:" + code.ToString(CultureInfo.InvariantCulture));
                return;
            }
            if (_closeState != CloseState.Idle)
            {
                return;
            }
            if (IsUpdatePending())
            {
                EnterUpdateHandoff();
                return;
            }
            bool restart = NativeDialogs.AskErrorActions(this, "后台服务进程已退出",
                "后台服务进程意外退出（退出码 " + code.ToString(CultureInfo.InvariantCulture) + "）。",
                HostLog.LogPath, "重启应用", "退出");
            _restartRequested = restart;
            CloseNow();
        }

        private void EnterUpdateHandoff()
        {
            if (_updateHandoff) return;
            _updateHandoff = true;
            _closeState = CloseState.UpdateHandoff;
            HostLog.Write("update", "handoff", null);
            ClosePopups();
            if (_sidecar != null && !_sidecar.HasExited)
            {
                Dictionary<string, object> payload = new Dictionary<string, object>();
                payload["reason"] = "update_handoff";
                _sidecar.SendRequest("shutdown", payload);
            }
            // If the sidecar does not exit promptly, release locks/exe anyway;
            // the service already stopped for the update transaction.
            // Sidecar waits up to 20 seconds for the owned service to shut
            // down gracefully during update handoff; leave a small margin
            // before forcing the host to release its Job object.
            ExitAfterDelayAsync(25000);
        }

        private async void ExitAfterDelayAsync(int delayMs)
        {
            await Task.Delay(delayMs);
            if (!IsDisposed) CloseNow();
        }

        // ---------------------------------------------------------------
        // WebView2 configuration and policy
        // ---------------------------------------------------------------
        private void ConfigureWebView(WebView2 view, CoreWebView2 core, bool isPopup, Form window)
        {
            CoreWebView2Settings settings = core.Settings;
            settings.IsStatusBarEnabled = false;
            settings.IsZoomControlEnabled = false;
            settings.IsSwipeNavigationEnabled = false;
            settings.IsPinchZoomEnabled = false;
            settings.AreDevToolsEnabled = HostBuildInfo.DevBuild && _options.DevTools;
            settings.AreDefaultContextMenusEnabled = true;
            settings.IsWebMessageEnabled = !isPopup;
            settings.AreBrowserAcceleratorKeysEnabled = true;
            settings.IsGeneralAutofillEnabled = false;
            settings.IsPasswordAutosaveEnabled = false;
            settings.IsBuiltInErrorPageEnabled = true;
            settings.IsReputationCheckingRequired = false;

            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args)
            {
                OnNavigationStarting(args);
            };
            core.FrameNavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args)
            {
                OnFrameNavigationStarting(args);
            };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs args)
            {
                HandleNewWindowRequested(args);
            };
            core.DownloadStarting += delegate(object sender, CoreWebView2DownloadStartingEventArgs args)
            {
                OnDownloadStarting(args);
            };
            core.WindowCloseRequested += delegate(object sender, object args)
            {
                if (isPopup) { try { window.Close(); } catch { } }
                else { BeginClose(); }
            };
            core.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs args)
            {
                OnProcessFailed(isPopup, window, args);
            };
            core.ContextMenuRequested += delegate(object sender, CoreWebView2ContextMenuRequestedEventArgs args)
            {
                OnContextMenuRequested(args);
            };
            core.DocumentTitleChanged += delegate(object sender, object args)
            {
                if (isPopup) UpdatePopupTitle(window, view);
            };
            if (!isPopup)
            {
                core.WebMessageReceived += delegate(object sender, CoreWebView2WebMessageReceivedEventArgs args)
                {
                    OnWebMessageReceived(args);
                };
                view.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
                {
                    OnMainNavigationCompleted(args);
                };
            }
            else
            {
                view.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
                {
                    if (!args.IsSuccess)
                    {
                        HostLog.Write("navigation", "popup_failed", "status=" + args.WebErrorStatus.ToString());
                    }
                };
            }
        }

        private static void UpdatePopupTitle(Form window, WebView2 view)
        {
            try
            {
                string title = "";
                if (view != null && view.CoreWebView2 != null)
                {
                    title = view.CoreWebView2.DocumentTitle ?? "";
                }
                if (title.Length > 120) title = title.Substring(0, 120);
                window.Text = string.IsNullOrEmpty(title) ? HostBuildInfo.ProductName : (HostBuildInfo.ProductName + " - " + title);
            }
            catch
            {
            }
        }

        private void OnNavigationStarting(CoreWebView2NavigationStartingEventArgs args)
        {
            string uri = args.Uri ?? "";
            if (IsAllowedNavigation(uri, true))
            {
                return;
            }
            if (IsExternalUri(uri))
            {
                args.Cancel = true;
                OpenExternal(uri);
                return;
            }
            args.Cancel = true;
            HostLog.Write("navigation", "blocked", "scheme=" + SafeScheme(uri));
        }

        private void OnFrameNavigationStarting(CoreWebView2NavigationStartingEventArgs args)
        {
            string uri = args.Uri ?? "";
            if (IsAllowedNavigation(uri, true))
            {
                return;
            }
            args.Cancel = true;
            HostLog.Write("navigation", "frame_blocked", "scheme=" + SafeScheme(uri));
        }

        private bool IsAllowedNavigation(string uri, bool allowBlob)
        {
            if (string.IsNullOrEmpty(uri)) return false;
            if (string.Equals(uri, "about:blank", StringComparison.OrdinalIgnoreCase)) return true;
            if (string.IsNullOrEmpty(_originPrefix)) return false;
            Uri parsed;
            if (!Uri.TryCreate(uri, UriKind.Absolute, out parsed)) return false;
            if (!string.IsNullOrEmpty(parsed.UserInfo)) return false;
            string scheme = parsed.Scheme.ToLowerInvariant();
            if (scheme == "blob")
            {
                if (!allowBlob) return false;
                return uri.StartsWith("blob:" + _originPrefix + "/", StringComparison.OrdinalIgnoreCase);
            }
            if (scheme == "http" || scheme == "https")
            {
                return GetOrigin(parsed) == _originPrefix;
            }
            return false;
        }

        private bool IsAllowedMessageSource(string uri)
        {
            if (string.IsNullOrEmpty(uri)) return false;
            if (string.Equals(uri, "about:blank", StringComparison.OrdinalIgnoreCase)) return false;
            return IsAllowedNavigation(uri, false);
        }

        private static string GetOrigin(Uri uri)
        {
            string host = uri.Host.ToLowerInvariant();
            if (host.IndexOf(':') >= 0 && host[0] != '[')
            {
                host = "[" + host + "]";
            }
            return uri.Scheme.ToLowerInvariant() + "://" + host + ":" + uri.Port.ToString(CultureInfo.InvariantCulture);
        }

        private bool IsExternalUri(string uri)
        {
            if (string.IsNullOrEmpty(uri) || uri.Length > 4096) return false;
            Uri parsed;
            if (!Uri.TryCreate(uri, UriKind.Absolute, out parsed)) return false;
            string scheme = parsed.Scheme.ToLowerInvariant();
            if (scheme == "mailto") return true;
            if (scheme == "http" || scheme == "https")
            {
                return GetOrigin(parsed) != _originPrefix;
            }
            return false;
        }

        private static string SafeScheme(string uri)
        {
            if (string.IsNullOrEmpty(uri)) return "empty";
            int colon = uri.IndexOf(':');
            if (colon <= 0 || colon > 24) return "other";
            StringBuilder builder = new StringBuilder();
            for (int i = 0; i < colon; i++)
            {
                char c = uri[i];
                if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '+' || c == '-' || c == '.')
                {
                    builder.Append(char.ToLowerInvariant(c));
                }
                else
                {
                    return "other";
                }
            }
            return builder.ToString();
        }

        private void OpenExternal(string uri)
        {
            if (string.IsNullOrEmpty(uri) || uri.Length > 4096) return;
            for (int i = 0; i < uri.Length; i++)
            {
                if (char.IsControl(uri[i])) return;
            }
            Uri parsed;
            if (!Uri.TryCreate(uri, UriKind.Absolute, out parsed)) return;
            string scheme = parsed.Scheme.ToLowerInvariant();
            if (scheme != "http" && scheme != "https" && scheme != "mailto") return;
            try
            {
                ProcessStartInfo info = new ProcessStartInfo(uri);
                info.UseShellExecute = true;
                Process.Start(info);
                HostLog.Write("navigation", "external_opened", "scheme=" + scheme);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("navigation", "external_open_failed", ex);
            }
        }

        private void HandleNewWindowRequested(CoreWebView2NewWindowRequestedEventArgs args)
        {
            if (_updateHandoff)
            {
                args.Handled = true;
                HostLog.Write("popup", "blocked_update_handoff", null);
                return;
            }
            string uri = args.Uri ?? "";
            string normalized = uri.Length == 0 ? "about:blank" : uri;
            if (IsExternalUri(normalized))
            {
                args.Handled = true;
                OpenExternal(normalized);
                return;
            }
            if (!IsAllowedNavigation(normalized, true))
            {
                args.Handled = true;
                HostLog.Write("popup", "blocked", "scheme=" + SafeScheme(normalized));
                return;
            }
            args.Handled = true;
            string targetUri = normalized;
            CoreWebView2Deferral deferral = args.GetDeferral();
            CreatePopupAsync(args, deferral, targetUri);
        }

        private async void CreatePopupAsync(CoreWebView2NewWindowRequestedEventArgs args, CoreWebView2Deferral deferral, string targetUri)
        {
            PopupWindow popup = null;
            bool popupFailed = false;
            try
            {
                if (_environment == null || IsDisposed || _updateHandoff)
                {
                    args.Handled = true;
                    return;
                }
                popup = new PopupWindow(_appIcon);
                PopupWindow created = popup;
                popup.FormClosed += delegate
                {
                    _popups.Remove(created);
                    HostLog.Write("popup", "closed", null);
                };
                _popups.Add(popup);
                popup.Show(this);
                await popup.View.EnsureCoreWebView2Async(_environment);
                ConfigureWebView(popup.View, popup.View.CoreWebView2, true, popup);
                args.NewWindow = popup.View.CoreWebView2;
                // WebView2 navigates the supplied CoreWebView2 to targetUri
                // itself; navigating it explicitly after assigning NewWindow
                // is not allowed by the WebView2 API.
                HostLog.Write("popup", "opened", null);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("popup", "init_failed", ex);
                try
                {
                    if (popup != null && !popup.IsDisposed) popup.Close();
                }
                catch
                {
                }
                popupFailed = true;
            }
            finally
            {
                try { deferral.Complete(); } catch { }
            }
            if (popupFailed)
            {
                try
                {
                    if (!IsDisposed)
                    {
                        NativeDialogs.ShowMessage(this, HostBuildInfo.ProductName, "无法创建预览窗口。\n日志：" + HostLog.LogPath, true);
                    }
                }
                catch
                {
                }
            }
        }

        private void OnDownloadStarting(CoreWebView2DownloadStartingEventArgs args)
        {
            try
            {
                string defaultPath = args.ResultFilePath ?? "";
                string suggested = "";
                try
                {
                    suggested = Path.GetFileName(defaultPath);
                }
                catch
                {
                    suggested = "";
                }
                if (string.IsNullOrEmpty(suggested))
                {
                    suggested = "download";
                }
                using (SaveFileDialog dialog = new SaveFileDialog())
                {
                    dialog.Title = "保存下载文件";
                    dialog.Filter = "所有文件 (*.*)|*.*";
                    dialog.FileName = suggested;
                    dialog.OverwritePrompt = true;
                    string initial = "";
                    try { initial = Path.GetDirectoryName(defaultPath); } catch { initial = ""; }
                    if (!string.IsNullOrEmpty(initial) && Directory.Exists(initial))
                    {
                        dialog.InitialDirectory = initial;
                    }
                    else
                    {
                        string downloads = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
                        if (Directory.Exists(downloads)) dialog.InitialDirectory = downloads;
                    }
                    DialogResult result = dialog.ShowDialog(this);
                    if (result != DialogResult.OK || string.IsNullOrEmpty(dialog.FileName))
                    {
                        args.Cancel = true;
                        args.Handled = true;
                        HostLog.Write("download", "cancelled", null);
                        return;
                    }
                    string chosenPath = dialog.FileName;
                    args.ResultFilePath = chosenPath;
                    args.Handled = true;
                    HostLog.Write("download", "save_selected", null);
                    CoreWebView2DownloadOperation operation = args.DownloadOperation;
                    if (operation != null)
                    {
                        bool notified = false;
                        operation.StateChanged += delegate(object sender, object eventArgs)
                        {
                            try
                            {
                                if (operation.State == CoreWebView2DownloadState.Completed)
                                {
                                    HostLog.Write("download", "completed", null);
                                }
                                else if (operation.State == CoreWebView2DownloadState.Interrupted)
                                {
                                    HostLog.Write("download", "interrupted", "reason=" + operation.InterruptReason.ToString());
                                    if (!notified)
                                    {
                                        notified = true;
                                        RunOnUi(delegate
                                        {
                                            if (!IsDisposed)
                                            {
                                                NativeDialogs.ShowMessage(this, "下载未完成", "文件保存被中断，请重试导出或另存。\n日志：" + HostLog.LogPath, true);
                                            }
                                        });
                                    }
                                }
                            }
                            catch
                            {
                            }
                        };
                    }
                }
            }
            catch (Exception ex)
            {
                HostLog.WriteException("download", "dialog_failed", ex);
                args.Cancel = true;
                args.Handled = true;
            }
        }

        private void OnContextMenuRequested(CoreWebView2ContextMenuRequestedEventArgs args)
        {
            try
            {
                if (args.MenuItems == null) return;
                for (int i = args.MenuItems.Count - 1; i >= 0; i--)
                {
                    CoreWebView2ContextMenuItem item = args.MenuItems[i] as CoreWebView2ContextMenuItem;
                    if (item == null) continue;
                    string name = (item.Name ?? "").ToLowerInvariant();
                    if (name == "reload" || name == "viewpagesource" || name == "inspect" || name == "back" || name == "forward")
                    {
                        args.MenuItems.RemoveAt(i);
                    }
                }
            }
            catch
            {
            }
        }

        private void OnProcessFailed(bool isPopup, Form window, CoreWebView2ProcessFailedEventArgs args)
        {
            HostLog.Write("webview", "process_failed", "kind=" + args.ProcessFailedKind.ToString() + " reason=" + args.Reason.ToString());
            if (isPopup)
            {
                try
                {
                    if (window != null && !window.IsDisposed) window.Close();
                }
                catch
                {
                }
                return;
            }
            if (args.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited)
            {
                _webViewAvailable = false;
                _skipPageQuery = true;
                if (_processFailedDialogOpen) return;
                _processFailedDialogOpen = true;
                RunOnUi(delegate
                {
                    bool restart = NativeDialogs.AskErrorActions(this, "浏览器组件已退出",
                        "用于显示界面的浏览器组件已意外退出。可以重启应用或退出。", HostLog.LogPath, "重启应用", "退出");
                    _processFailedDialogOpen = false;
                    if (restart)
                    {
                        _restartRequested = true;
                        BeginClose();
                    }
                    else
                    {
                        BeginClose();
                    }
                });
                return;
            }
            if (args.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited
                || args.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessUnresponsive
                || args.ProcessFailedKind == CoreWebView2ProcessFailedKind.FrameRenderProcessExited)
            {
                if (_processFailedDialogOpen) return;
                _processFailedDialogOpen = true;
                RunOnUi(delegate
                {
                    bool reload = NativeDialogs.ShowChoice(this, "页面进程异常",
                        "页面渲染进程已停止或长时间无响应。\n\n重新加载页面可恢复；退出将关闭应用。",
                        "重新加载页面", "退出应用", true, true);
                    _processFailedDialogOpen = false;
                    if (reload && _webView != null && _webView.CoreWebView2 != null)
                    {
                        try { _webView.Reload(); } catch (Exception ex) { HostLog.WriteException("webview", "reload_failed", ex); }
                    }
                    else
                    {
                        BeginClose();
                    }
                });
            }
        }

        private void OnMainNavigationCompleted(CoreWebView2NavigationCompletedEventArgs args)
        {
            if (!args.IsSuccess)
            {
                string source = "";
                try { source = _webView.CoreWebView2.Source ?? ""; } catch { }
                if (string.Equals(source, "about:blank", StringComparison.OrdinalIgnoreCase)) return;
                HostLog.Write("navigation", "main_failed", "status=" + args.WebErrorStatus.ToString());
                if (_pageLoaded) return;
                bool retry = NativeDialogs.ShowChoice(this, "页面加载失败",
                    "无法打开应用页面（" + args.WebErrorStatus.ToString() + "）。\n日志：" + HostLog.LogPath,
                    "重试", "退出应用", true, true);
                if (retry)
                {
                    try
                    {
                        if (_webView != null && _webView.CoreWebView2 != null) _webView.CoreWebView2.Navigate(_baseUrl);
                    }
                    catch (Exception ex)
                    {
                        HostLog.WriteException("navigation", "retry_failed", ex);
                    }
                }
                else
                {
                    BeginClose();
                }
                return;
            }
            string current = "";
            try { current = _webView.CoreWebView2.Source ?? ""; } catch { }
            if (!string.IsNullOrEmpty(_originPrefix) && current.StartsWith(_originPrefix + "/", StringComparison.OrdinalIgnoreCase))
            {
                _pageLoaded = true;
                HideLoading();
                HostLog.Write("page", "loaded", null);
                try { _webView.Focus(); } catch { }
            }
            else if (string.Equals(current, "about:blank", StringComparison.OrdinalIgnoreCase))
            {
                // Initial blank page; keep loading overlay until the app origin loads.
            }
        }

        private void NavigateToBaseUrl()
        {
            if (string.IsNullOrEmpty(_baseUrl) || _webView == null || _webView.CoreWebView2 == null)
            {
                ShowStartupErrorAndClose("启动失败", "桌面页面尚未就绪，无法打开应用地址。", true);
                return;
            }
            try
            {
                _webView.CoreWebView2.Navigate(_baseUrl);
                HostLog.Write("navigation", "app_url", "port=" + _port.ToString(CultureInfo.InvariantCulture));
            }
            catch (Exception ex)
            {
                HostLog.WriteException("navigation", "navigate_failed", ex);
                ShowStartupErrorAndClose("启动失败", "无法打开应用页面。", true);
            }
        }

        private void OnWebMessageReceived(CoreWebView2WebMessageReceivedEventArgs args)
        {
            string source = "";
            try { source = args.Source ?? ""; } catch { source = ""; }
            if (!IsAllowedMessageSource(source))
            {
                HostLog.Write("protocol", "web_message_blocked", "scheme=" + SafeScheme(source));
                return;
            }
            Dictionary<string, object> message = null;
            try
            {
                string json = args.WebMessageAsJson;
                message = JsonUtil.ParseObject(json);
                if (message == null)
                {
                    string text = JsonUtil.ParseJsonString(json);
                    if (!string.IsNullOrEmpty(text))
                    {
                        message = JsonUtil.ParseObject(text);
                    }
                }
            }
            catch
            {
                message = null;
            }
            if (message == null) return;
            if (JsonUtil.GetInt(message, "v", 0) != 1) return;
            string type = JsonUtil.GetString(message, "type", "");
            if (type == "close-app")
            {
                BeginClose();
                return;
            }
            if (type == "flush-result")
            {
                string requestId = JsonUtil.GetString(message, "requestId", "");
                if (_flushWaiter != null && requestId == _flushRequestId)
                {
                    Dictionary<string, object> result = JsonUtil.GetObject(message, "result");
                    _flushWaiter.TrySetResult(result ?? new Dictionary<string, object>());
                }
                return;
            }
            if (type == "update-started")
            {
                // The update route writes updates/pending-restart.json before it
                // answers, so entering handoff here avoids waiting for the
                // sidecar's next monitor tick.  Requiring the marker keeps a
                // stray page message from stopping the service or exiting.
                HostLog.Write("update", "notify_started", null);
                if (IsUpdatePending())
                {
                    EnterUpdateHandoff();
                }
                return;
            }
        }

        private void OnFormResize(object sender, EventArgs e)
        {
            try
            {
                if (_webView == null || _webView.CoreWebView2 == null) return;
                bool minimized = WindowState == FormWindowState.Minimized;
                if (minimized && !_suspendedHint)
                {
                    _suspendedHint = true;
                    // Conservative memory hint; failures are ignored and do not
                    // affect rendering. Full TrySuspend requires the controller.
                    _webView.CoreWebView2.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low;
                }
                else if (!minimized && _suspendedHint)
                {
                    _suspendedHint = false;
                    _webView.CoreWebView2.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Normal;
                }
            }
            catch
            {
            }
        }

        // ---------------------------------------------------------------
        // Close state machine
        // ---------------------------------------------------------------
        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            if (_allowClose) return;
            e.Cancel = true;
            if (_updateHandoff)
            {
                NativeDialogs.ShowMessage(this, HostBuildInfo.ProductName, "正在更新，完成后会自动打开。", false);
                return;
            }
            if (_closeState != CloseState.Idle)
            {
                return;
            }
            BeginClose();
        }

        private void BeginClose()
        {
            if (_allowClose || _closeState != CloseState.Idle) return;
            if (_updateHandoff)
            {
                NativeDialogs.ShowMessage(this, HostBuildInfo.ProductName, "正在更新，完成后会自动打开。", false);
                return;
            }
            if (_devMode)
            {
                _closeState = CloseState.Done;
                ClosePopups();
                _allowClose = true;
                Close();
                return;
            }
            _closeState = CloseState.Closing;
            HostLog.Write("close", "begin", null);
            _closeInProgress = true;
            RunCloseFlowAsync();
        }

        private void CancelClose()
        {
            _closeState = CloseState.Idle;
            _closeInProgress = false;
            HostLog.Write("close", "cancelled", null);
            try
            {
                if (_webView != null) _webView.Focus();
            }
            catch
            {
            }
        }

        private void CloseNow()
        {
            if (_allowClose) return;
            _closeState = CloseState.Done;
            _closeInProgress = false;
            ClosePopups();
            _allowClose = true;
            HostLog.Write("close", "closing_window", null);
            try { Close(); } catch { }
        }

        private void ClosePopups()
        {
            Form[] copy = _popups.ToArray();
            for (int i = 0; i < copy.Length; i++)
            {
                try
                {
                    if (copy[i] != null && !copy[i].IsDisposed) copy[i].Close();
                }
                catch
                {
                }
            }
            _popups.Clear();
        }

        private async void RunCloseFlowAsync()
        {
            try
            {
                bool proceed = await ConfirmPageStateAsync();
                if (!proceed)
                {
                    CancelClose();
                    return;
                }
                await StopServiceAsync();
            }
            catch (Exception ex)
            {
                HostLog.WriteException("close", "exception", ex);
                NativeDialogs.ShowMessage(this, "关闭异常", "关闭过程中出现异常，已尝试停止后台服务。\n日志：" + HostLog.LogPath, true);
                CloseNow();
            }
        }

        private async Task<bool> ConfirmPageStateAsync()
        {
            if (_devMode || _skipPageQuery || !_pageLoaded || !_webViewAvailable || _webView == null || _webView.CoreWebView2 == null)
            {
                return true;
            }
            bool flushTried = false;
            List<string> flushRemaining = new List<string>();
            while (true)
            {
                _closeState = CloseState.Querying;
                PageCloseQuery query = await QueryCloseStateAsync(2000);
                if (query.TimedOut)
                {
                    bool retry = NativeDialogs.ShowChoice(this, "关闭确认",
                        "页面未响应关闭状态查询（已等待约 2 秒）。\n\n可以继续等待页面响应，或取消关闭。",
                        "继续等待", "取消关闭", true, true);
                    if (!retry) return false;
                    continue;
                }
                if (!query.Available || query.State == null)
                {
                    bool closeAnyway = NativeDialogs.ShowChoice(this, "关闭确认",
                        "无法读取页面的未保存状态。\n\n是否仍然关闭应用？\n（选择“关闭应用”会直接停止后台服务并退出。）",
                        "关闭应用", "取消", false, true);
                    return closeAnyway;
                }
                Dictionary<string, object> state = query.State;
                bool dirty = JsonUtil.GetBool(state, "dirty", false);
                object[] reasons = JsonUtil.GetArray(state, "reasons");
                object[] tasks = JsonUtil.GetArray(state, "activeTasks");
                bool canFlush = JsonUtil.GetBool(state, "canFlush", false);
                bool hasReasons = reasons != null && reasons.Length > 0;
                bool hasTasks = tasks != null && tasks.Length > 0;
                bool hasIssues = dirty || hasReasons || hasTasks;
                if (!hasIssues && flushRemaining.Count == 0) return true;

                if (!flushTried && canFlush)
                {
                    flushTried = true;
                    _closeState = CloseState.Confirming;
                    FlushOutcome outcome = await FlushBeforeCloseAsync(5000);
                    if (!outcome.Ok)
                    {
                        bool retry = NativeDialogs.ShowChoice(this, "关闭确认",
                            "页面的保存/清理操作尚未完成（已等待约 5 秒）。\n\n可以继续等待，或取消关闭。",
                            "继续等待", "取消关闭", true, true);
                        if (!retry) return false;
                        flushTried = false;
                        continue;
                    }
                    flushRemaining = outcome.Remaining;
                    continue;
                }

                _closeState = CloseState.Confirming;
                string message = BuildCloseConfirmMessage(reasons, tasks, flushRemaining);
                bool proceed = NativeDialogs.ShowChoice(this, "关闭 QSmith Studio",
                    message + "\n\n关闭将放弃未保存的编辑或中断正在运行的任务。是否放弃并关闭？",
                    "放弃并关闭", "取消", false, true);
                return proceed;
            }
        }

        private static string BuildCloseConfirmMessage(object[] reasons, object[] tasks, List<string> extraReasons = null)
        {
            StringBuilder builder = new StringBuilder();
            builder.Append("关闭前请确认：");
            int count = 0;
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            if (reasons != null)
            {
                for (int i = 0; i < reasons.Length && count < 6; i++)
                {
                    Dictionary<string, object> reason = reasons[i] as Dictionary<string, object>;
                    if (reason == null) continue;
                    string text = JsonUtil.GetString(reason, "message", "");
                    if (text.Length > 160) text = text.Substring(0, 160);
                    if (text.Length > 0 && seen.Add(text))
                    {
                        builder.Append("\n• " + text);
                        count++;
                    }
                }
            }
            if (tasks != null)
            {
                for (int i = 0; i < tasks.Length && count < 8; i++)
                {
                    Dictionary<string, object> task = tasks[i] as Dictionary<string, object>;
                    if (task == null) continue;
                    string kind = JsonUtil.GetString(task, "kind", "任务");
                    string state = JsonUtil.GetString(task, "state", "");
                    if (kind.Length > 40) kind = kind.Substring(0, 40);
                    if (state.Length > 40) state = state.Substring(0, 40);
                    string text = "正在运行的任务：" + kind + (state.Length > 0 ? "（" + state + "）" : "");
                    if (seen.Add(text))
                    {
                        builder.Append("\n• " + text);
                        count++;
                    }
                }
            }
            if (extraReasons != null)
            {
                for (int i = 0; i < extraReasons.Count && count < 8; i++)
                {
                    string text = extraReasons[i] ?? "";
                    if (text.Length > 160) text = text.Substring(0, 160);
                    if (text.Length > 0 && seen.Add(text))
                    {
                        builder.Append("\n• " + text);
                        count++;
                    }
                }
            }
            if (count == 0) builder.Append("\n• 有未保存的编辑");
            return builder.ToString();
        }

        private async Task<PageCloseQuery> QueryCloseStateAsync(int timeoutMs)
        {
            PageCloseQuery result = new PageCloseQuery();
            string script = "(function(){try{if(typeof window.__qsmithCloseState!=='function'){return JSON.stringify({available:false});}var s=window.__qsmithCloseState();if(!s||typeof s!=='object'){return JSON.stringify({available:false,invalid:true});}return JSON.stringify({available:true,state:s});}catch(e){return JSON.stringify({available:false,error:true});}})()";
            Task<string> task;
            try
            {
                task = _webView.ExecuteScriptAsync(script);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("close", "query_exception", ex);
                result.Available = false;
                return result;
            }
            Task completed = await Task.WhenAny(task, Task.Delay(timeoutMs));
            if (completed != task)
            {
                result.TimedOut = true;
                HostLog.Write("close", "query_timeout", null);
                return result;
            }
            string raw;
            try
            {
                raw = await task;
            }
            catch (Exception ex)
            {
                HostLog.WriteException("close", "query_failed", ex);
                result.Available = false;
                return result;
            }
            string inner = JsonUtil.ParseJsonString(raw);
            if (string.IsNullOrEmpty(inner))
            {
                result.Available = false;
                return result;
            }
            Dictionary<string, object> wrapper = JsonUtil.ParseObject(inner);
            if (wrapper == null)
            {
                result.Available = false;
                return result;
            }
            bool available = JsonUtil.GetBool(wrapper, "available", false);
            if (!available)
            {
                result.Available = false;
                return result;
            }
            Dictionary<string, object> state = JsonUtil.GetObject(wrapper, "state");
            if (state == null)
            {
                result.Available = false;
                return result;
            }
            result.Available = true;
            result.State = state;
            return result;
        }

        private sealed class FlushOutcome
        {
            public bool Ok;
            public List<string> Remaining = new List<string>();
        }

        private async Task<FlushOutcome> FlushBeforeCloseAsync(int timeoutMs)
        {
            FlushOutcome outcome = new FlushOutcome();
            Stopwatch elapsed = Stopwatch.StartNew();
            _flushCounter++;
            string requestId = "flush-" + _flushCounter.ToString(CultureInfo.InvariantCulture);
            _flushRequestId = requestId;
            _flushWaiter = new TaskCompletionSource<Dictionary<string, object>>();
            string script = "(function(){try{var rid=" + JsonUtil.Serialize(requestId) + ";function post(o){try{window.chrome.webview.postMessage(JSON.stringify(o));}catch(e){}}if(typeof window.__qsmithFlushBeforeClose!=='function'){post({v:1,type:'flush-result',requestId:rid,result:{ok:false,remaining:['missing'],errors:['missing']}});return;}Promise.resolve(window.__qsmithFlushBeforeClose()).then(function(r){post({v:1,type:'flush-result',requestId:rid,result:r||null});},function(){post({v:1,type:'flush-result',requestId:rid,result:{ok:false,remaining:['rejected'],errors:['rejected']}});});}catch(e){try{window.chrome.webview.postMessage(JSON.stringify({v:1,type:'flush-result',requestId:" + JsonUtil.Serialize(requestId) + ",result:{ok:false,remaining:['exception'],errors:['exception']}}));}catch(x){}}})()";
            Task invokeTask;
            try
            {
                invokeTask = _webView.ExecuteScriptAsync(script);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("close", "flush_invoke_failed", ex);
                return outcome;
            }
            Task invokeCompleted = await Task.WhenAny(invokeTask, Task.Delay(timeoutMs));
            if (invokeCompleted != invokeTask)
            {
                HostLog.Write("close", "flush_invoke_timeout", null);
                return outcome;
            }
            try
            {
                await invokeTask;
            }
            catch (Exception ex)
            {
                HostLog.WriteException("close", "flush_invoke_failed", ex);
                return outcome;
            }
            Task<Dictionary<string, object>> waitTask = _flushWaiter.Task;
            int remainingMs = Math.Max(1, timeoutMs - (int)elapsed.ElapsedMilliseconds);
            Task completed = await Task.WhenAny(waitTask, Task.Delay(remainingMs));
            if (completed != waitTask)
            {
                HostLog.Write("close", "flush_timeout", null);
                return outcome;
            }
            Dictionary<string, object> flushResult;
            try
            {
                flushResult = await waitTask;
            }
            catch
            {
                return outcome;
            }
            bool ok = JsonUtil.GetBool(flushResult, "ok", false);
            HostLog.Write("close", "flush_result", "ok=" + (ok ? "true" : "false"));
            outcome.Ok = ok;
            object[] remainingItems = JsonUtil.GetArray(flushResult, "remaining");
            if (remainingItems != null)
            {
                for (int i = 0; i < remainingItems.Length && outcome.Remaining.Count < 8; i++)
                {
                    Dictionary<string, object> item = remainingItems[i] as Dictionary<string, object>;
                    string message = item != null
                        ? JsonUtil.GetString(item, "message", "")
                        : (remainingItems[i] as string ?? "");
                    if (message.Length > 200) message = message.Substring(0, 200);
                    if (message.Length > 0) outcome.Remaining.Add(message);
                }
            }
            return outcome;
        }

        private async Task StopServiceAsync()
        {
            if (_sidecar == null || _sidecar.HasExited)
            {
                bool stopped = await TryFallbackShutdownAsync();
                if (!stopped && !SafeServiceAlreadyGone())
                {
                    bool proceed = await ResolveUncertainStopAsync();
                    if (!proceed) return;
                }
                CloseNow();
                return;
            }
            _closeState = CloseState.Stopping;
            HostLog.Write("close", "stop_service", null);
            while (true)
            {
                if (_sidecar == null || _sidecar.HasExited)
                {
                    bool stopped = await TryFallbackShutdownAsync();
                    if (!stopped && !SafeServiceAlreadyGone())
                    {
                        bool proceed = await ResolveUncertainStopAsync();
                        if (!proceed) return;
                    }
                    CloseNow();
                    return;
                }
                _shutdownWaiter = new TaskCompletionSource<string>();
                Dictionary<string, object> payload = new Dictionary<string, object>();
                payload["reason"] = "user_close";
                string requestId = _sidecar.SendRequest("shutdown", payload);
                if (requestId == null)
                {
                    bool proceed = await ResolveUncertainStopAsync();
                    if (!proceed) return;
                    continue;
                }
                Task<string> waitTask = _shutdownWaiter.Task;
                Task completed = await Task.WhenAny(waitTask, Task.Delay(30000));
                if (completed == waitTask)
                {
                    string outcome = waitTask.Result;
                    _shutdownWaiter = null;
                    if (outcome == "ok")
                    {
                        _closeState = CloseState.WaitingExit;
                        await WaitForSidecarExitAsync(2000);
                        CloseNow();
                        return;
                    }
                    if (outcome.StartsWith("exited:"))
                    {
                        _shutdownWaiter = null;
                        bool stopped = await TryFallbackShutdownAsync();
                        if (!stopped && !SafeServiceAlreadyGone())
                        {
                            bool proceed = await ResolveUncertainStopAsync();
                            if (!proceed) return;
                        }
                        CloseNow();
                        return;
                    }
                    // ok=false from sidecar after its own wait timeout.
                    bool keepWaiting = ShowShutdownTimeoutDialog(outcome.Substring(7));
                    if (!keepWaiting)
                    {
                        if (ConfirmForceClose())
                        {
                            ForceClose();
                            return;
                        }
                    }
                    continue;
                }
                _shutdownWaiter = null;
                bool keepWaitingOnTimeout = ShowShutdownTimeoutDialog("timeout");
                if (!keepWaitingOnTimeout)
                {
                    if (ConfirmForceClose())
                    {
                        ForceClose();
                        return;
                    }
                }
            }
        }

        private bool SafeServiceAlreadyGone()
        {
            if (_port <= 0) return true;
            return !IsPortAccepting(_port);
        }

        private bool ShowShutdownTimeoutDialog(string detail)
        {
            HostLog.Write("shutdown", "timeout_dialog", "detail=" + detail);
            return NativeDialogs.ShowChoice(this, "正在关闭题库服务",
                "后台服务仍在关闭中，请稍候。\n\n可以继续等待服务完成优雅退出，或强制关闭（可能中断正在写入的数据）。\n日志：" + HostLog.LogPath,
                "继续等待", "强制关闭", true, true);
        }

        private bool ConfirmForceClose()
        {
            return NativeDialogs.ShowChoice(this, "强制关闭",
                "强制关闭会结束后台服务及其子进程，可能中断正在写入的数据。\n\n确认强制关闭吗？",
                "强制关闭", "继续等待", false, true);
        }

        private async Task<bool> ResolveUncertainStopAsync()
        {
            while (true)
            {
                bool keepWaiting = NativeDialogs.ShowChoice(this, "正在关闭题库服务",
                    "后台服务可能尚未完全停止。\n\n继续等待会再次尝试优雅停止；强制关闭会结束本次启动的服务进程。\n日志：" + HostLog.LogPath,
                    "继续等待", "强制关闭", true, true);
                if (keepWaiting)
                {
                    bool stopped = await TryFallbackShutdownAsync();
                    if (stopped || SafeServiceAlreadyGone()) return true;
                    continue;
                }
                if (ConfirmForceClose())
                {
                    ForceClose();
                    return false;
                }
            }
        }

        private void ForceClose()
        {
            HostLog.Write("close", "force", null);
            if (_sidecar != null)
            {
                try { _sidecar.Terminate(); } catch { }
            }
            ClosePopups();
            _allowClose = true;
            _closeState = CloseState.Done;
            try { Close(); } catch { }
        }

        private async Task WaitForSidecarExitAsync(int timeoutMs)
        {
            Stopwatch watch = Stopwatch.StartNew();
            while (_sidecar != null && !_sidecar.HasExited && watch.ElapsedMilliseconds < timeoutMs)
            {
                await Task.Delay(50);
            }
        }

        private string ReadLocalToken()
        {
            try
            {
                string path = Path.Combine(_root, ".system_generated", "local_token");
                if (!File.Exists(path)) return null;
                string token = File.ReadAllText(path, Encoding.UTF8).Trim();
                if (token.Length < 16 || token.Length > 4096) return null;
                return token;
            }
            catch
            {
                return null;
            }
        }

        private bool PostFallbackShutdown(string token)
        {
            try
            {
                if (_port <= 0 || string.IsNullOrEmpty(_launchId)) return false;
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + _port.ToString(CultureInfo.InvariantCulture) + "/api/shutdown");
                request.Method = "POST";
                request.Proxy = null;
                request.Timeout = 5000;
                request.ReadWriteTimeout = 5000;
                request.ContentLength = 0;
                request.Headers["X-Local-Token"] = token;
                request.Headers["X-QSmith-Launch-ID"] = _launchId;
                request.Headers["X-MathBank-Launch-ID"] = _launchId;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                {
                    int status = (int)response.StatusCode;
                    return status >= 200 && status < 300;
                }
            }
            catch (WebException webException)
            {
                HttpWebResponse response = webException.Response as HttpWebResponse;
                if (response != null)
                {
                    try
                    {
                        int status = (int)response.StatusCode;
                        response.Close();
                        return status >= 200 && status < 300;
                    }
                    catch
                    {
                    }
                }
                return false;
            }
            catch
            {
                return false;
            }
        }

        private static bool IsPortAccepting(int port)
        {
            try
            {
                using (TcpClient client = new TcpClient())
                {
                    IAsyncResult result = client.BeginConnect("127.0.0.1", port, null, null);
                    bool completed = result.AsyncWaitHandle.WaitOne(300, false);
                    if (!completed) return false;
                    try
                    {
                        client.EndConnect(result);
                        return true;
                    }
                    catch
                    {
                        return false;
                    }
                }
            }
            catch
            {
                return false;
            }
        }

        private async Task<bool> TryFallbackShutdownAsync()
        {
            if (_port <= 0 || string.IsNullOrEmpty(_launchId) || string.IsNullOrEmpty(_mode)) return false;
            string token = ReadLocalToken();
            if (string.IsNullOrEmpty(token)) return false;
            HostLog.Write("shutdown", "fallback_request", null);
            bool posted = await Task.Run(delegate { return PostFallbackShutdown(token); });
            if (!posted)
            {
                HostLog.Write("shutdown", "fallback_post_failed", null);
                return false;
            }
            for (int attempt = 0; attempt < 60; attempt++)
            {
                bool open = await Task.Run(delegate { return IsPortAccepting(_port); });
                if (!open) return true;
                await Task.Delay(200);
            }
            HostLog.Write("shutdown", "fallback_timeout", null);
            return false;
        }

        private void OnFormClosed(object sender, FormClosedEventArgs e)
        {
            HostLog.Write("lifecycle", "form_closed", null);
            if (_messageFilter != null)
            {
                try { Application.RemoveMessageFilter(_messageFilter); } catch { }
                _messageFilter = null;
            }
            ClosePopups();
            try
            {
                if (_webView != null)
                {
                    _webView.Dispose();
                    _webView = null;
                }
            }
            catch
            {
            }
            if (_sidecar != null)
            {
                try { _sidecar.Dispose(); } catch { }
                _sidecar = null;
            }
            if (_desktopLock != null)
            {
                try { _desktopLock.Dispose(); } catch { }
            }
            if (_singleInstance != null)
            {
                try { _singleInstance.Dispose(); } catch { }
            }
            if (_restartRequested)
            {
                try
                {
                    ProcessStartInfo info = new ProcessStartInfo(Application.ExecutablePath, _options.RawArguments);
                    info.UseShellExecute = false;
                    info.WorkingDirectory = _root;
                    Process.Start(info);
                    HostLog.Write("lifecycle", "restart_spawned", null);
                }
                catch (Exception ex)
                {
                    HostLog.WriteException("lifecycle", "restart_failed", ex);
                }
            }
            HostLog.Write("lifecycle", "exit", null);
        }
    }

    // ---------------------------------------------------------------------
    // Non-GUI self-test / smoke-test runner
    // ---------------------------------------------------------------------
    internal static class SmokeRunner
    {
        public static string ResolveRoot(HostOptions options)
        {
            if (!string.IsNullOrEmpty(options.Root))
            {
                return Path.GetFullPath(options.Root);
            }
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            if (HostBuildInfo.DevBuild)
            {
                string current = baseDir;
                for (int i = 0; i < 5; i++)
                {
                    if (File.Exists(Path.Combine(current, "scripts", "desktop_service.py"))
                        && File.Exists(Path.Combine(current, "main.py")))
                    {
                        return Path.GetFullPath(current);
                    }
                    DirectoryInfo parent = Directory.GetParent(current);
                    if (parent == null) break;
                    current = parent.FullName;
                }
            }
            return Path.GetFullPath(baseDir);
        }

        private static string DefaultReportPath(HostOptions options, string root, string name)
        {
            if (!string.IsNullOrEmpty(options.SmokeReport))
            {
                return Path.GetFullPath(options.SmokeReport);
            }
            return Path.Combine(root, ".system_generated", name);
        }

        private static void WriteReport(string path, Dictionary<string, object> report)
        {
            string directory = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            string temporary = path + ".tmp";
            File.WriteAllText(temporary, JsonUtil.Serialize(report), new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temporary, path, null);
            else File.Move(temporary, path);
        }

        public static bool CheckRuntime(out string version, out string detail)
        {
            version = "";
            detail = "";
            string runtimeDir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, HostBuildInfo.RuntimeDirName);
            string loader = Path.Combine(runtimeDir, "WebView2Loader.dll");
            if (!File.Exists(loader))
            {
                detail = "missing-loader";
                return false;
            }
            try
            {
                CoreWebView2Environment.SetLoaderDllFolderPath(runtimeDir);
                version = CoreWebView2Environment.GetAvailableBrowserVersionString();
                if (string.IsNullOrEmpty(version))
                {
                    detail = "missing-runtime";
                    return false;
                }
                return true;
            }
            catch (WebView2RuntimeNotFoundException)
            {
                detail = "missing-runtime";
                return false;
            }
            catch (Exception ex)
            {
                detail = "runtime-error:" + ex.GetType().Name;
                return false;
            }
        }

        public static int RunSelfTest(HostOptions options, string root)
        {
            Dictionary<string, object> report = new Dictionary<string, object>();
            bool ok = true;
            try
            {
                report["mode"] = "self-test";
                report["host_version"] = HostBuildInfo.HostVersion;
                report["ipc_protocol_version"] = HostBuildInfo.IpcProtocolVersion;
                report["dev_build"] = HostBuildInfo.DevBuild;
                report["root"] = root;
                string runtimeVersion;
                string runtimeDetail;
                bool runtimeOk = CheckRuntime(out runtimeVersion, out runtimeDetail);
                report["runtime_available"] = runtimeOk;
                report["runtime_version"] = runtimeVersion;
                report["runtime_detail"] = runtimeDetail;
                string runtimeDir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, HostBuildInfo.RuntimeDirName);
                report["runtime_loader_exists"] = File.Exists(Path.Combine(runtimeDir, "WebView2Loader.dll"));
                if (!(bool)report["runtime_loader_exists"]) ok = false;

                bool jobOk = false;
                try
                {
                    using (JobObject job = new JobObject())
                    {
                        jobOk = job.IsValid;
                    }
                }
                catch (Exception ex)
                {
                    HostLog.WriteException("self_test", "job_failed", ex);
                    report["job_error"] = ex.GetType().Name;
                }
                report["job_object_ok"] = jobOk;
                if (!jobOk) ok = false;

                string mutexName;
                using (SingleInstance single = new SingleInstance())
                {
                    bool created = single.TryAcquire(root, options != null && !string.IsNullOrEmpty(options.DevUrl), out mutexName);
                    report["single_instance_scope"] = single.MutexName;
                    report["single_instance_created"] = created;
                }
                report["desktop_lock_path"] = Path.Combine(root, ".system_generated", "desktop.lock");
                report["state_path"] = Path.Combine(root, ".system_generated", "desktop-state.json");
                report["log_path"] = HostLog.LogPath;
                report["ok"] = ok;
                string reportPath = DefaultReportPath(options, root, "host-self-test.json");
                report["report_path"] = reportPath;
                WriteReport(reportPath, report);
                return ok ? 0 : 1;
            }
            catch (Exception ex)
            {
                HostLog.WriteException("self_test", "exception", ex);
                try
                {
                    report["ok"] = false;
                    report["error"] = ex.GetType().Name;
                    WriteReport(DefaultReportPath(options, root, "host-self-test.json"), report);
                }
                catch
                {
                }
                return 1;
            }
        }

        public static int RunSmokeTest(HostOptions options, string root)
        {
            Dictionary<string, object> report = new Dictionary<string, object>();
            bool ok = false;
            SidecarClient sidecar = null;
            try
            {
                report["mode"] = "smoke-test";
                report["host_version"] = HostBuildInfo.HostVersion;
                report["ipc_protocol_version"] = HostBuildInfo.IpcProtocolVersion;
                report["dev_build"] = HostBuildInfo.DevBuild;
                report["root"] = root;
                string runtimeVersion;
                string runtimeDetail;
                bool runtimeOk = CheckRuntime(out runtimeVersion, out runtimeDetail);
                report["runtime_available"] = runtimeOk;
                report["runtime_version"] = runtimeVersion;
                report["runtime_detail"] = runtimeDetail;
                report["log_path"] = HostLog.LogPath;

                string python = MainForm.ResolvePython(root, options.PythonOverride);
                report["python"] = python;
                if (string.IsNullOrEmpty(python))
                {
                    report["error"] = "python_missing";
                    string missingPath = DefaultReportPath(options, root, "host-smoke.json");
                    report["report_path"] = missingPath;
                    WriteReport(missingPath, report);
                    return 1;
                }
                sidecar = new SidecarClient(root, python);

                ManualResetEventSlim helloEvent = new ManualResetEventSlim(false);
                ManualResetEventSlim statusEvent = new ManualResetEventSlim(false);
                ManualResetEventSlim shutdownEvent = new ManualResetEventSlim(false);
                ManualResetEventSlim exitEvent = new ManualResetEventSlim(false);
                Dictionary<string, object> helloPayload = null;
                Dictionary<string, object> statusPayload = null;
                Dictionary<string, object> shutdownPayload = null;
                string statusRequestId = null;
                int exitCode = int.MinValue;
                object stateLock = new object();

                sidecar.Start(
                    delegate(Action action) { action(); },
                    delegate(Dictionary<string, object> message)
                    {
                        lock (stateLock)
                        {
                            string type = JsonUtil.GetString(message, "type", "");
                            Dictionary<string, object> payload = JsonUtil.GetObject(message, "payload");
                            if (type == "hello")
                            {
                                helloPayload = payload;
                                helloEvent.Set();
                            }
                            else if (type == "status")
                            {
                                if (statusRequestId == null || JsonUtil.GetString(message, "id", "") == statusRequestId)
                                {
                                    statusPayload = payload;
                                    statusEvent.Set();
                                }
                            }
                            else if (type == "shutdown_complete")
                            {
                                shutdownPayload = payload;
                                shutdownEvent.Set();
                            }
                        }
                    },
                    delegate(int code)
                    {
                        exitCode = code;
                        exitEvent.Set();
                    });

                if (!helloEvent.Wait(15000) || helloPayload == null)
                {
                    report["error"] = "hello_timeout";
                }
                else
                {
                    report["hello"] = helloPayload;
                    int ipc = JsonUtil.GetInt(helloPayload, "ipc_version", 0);
                    if (ipc != HostBuildInfo.IpcProtocolVersion)
                    {
                        report["error"] = "ipc_mismatch";
                    }
                    else
                    {
                        Dictionary<string, object> queryPayload = new Dictionary<string, object>();
                        statusRequestId = sidecar.SendRequest("query_status", queryPayload);
                        if (!statusEvent.Wait(5000) || statusPayload == null)
                        {
                            report["error"] = "status_timeout";
                        }
                        else
                        {
                            report["status"] = statusPayload;
                            Dictionary<string, object> shutdownRequest = new Dictionary<string, object>();
                            shutdownRequest["reason"] = "smoke_test";
                            string shutdownId = sidecar.SendRequest("shutdown", shutdownRequest);
                            if (shutdownId == null || !shutdownEvent.Wait(10000) || shutdownPayload == null)
                            {
                                report["error"] = "shutdown_timeout";
                            }
                            else
                            {
                                report["shutdown"] = shutdownPayload;
                                bool shutdownOk = JsonUtil.GetBool(shutdownPayload, "ok", false);
                                if (!shutdownOk)
                                {
                                    report["error"] = "shutdown_failed";
                                }
                                else if (!exitEvent.Wait(10000))
                                {
                                    report["error"] = "exit_timeout";
                                }
                                else
                                {
                                    report["sidecar_exit_code"] = exitCode;
                                    report["invalid_protocol_lines"] = sidecar.InvalidProtocolLines;
                                    if (exitCode == 0 && sidecar.InvalidProtocolLines == 0)
                                    {
                                        ok = true;
                                        report["error"] = "";
                                    }
                                    else
                                    {
                                        report["error"] = "exit_or_protocol_error";
                                    }
                                }
                            }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                HostLog.WriteException("smoke_test", "exception", ex);
                report["error"] = ex.GetType().Name + ": " + ex.Message;
            }
            finally
            {
                if (sidecar != null)
                {
                    try { sidecar.Dispose(); } catch { }
                }
            }
            report["ok"] = ok;
            try
            {
                string reportPath = DefaultReportPath(options, root, "host-smoke.json");
                report["report_path"] = reportPath;
                WriteReport(reportPath, report);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("smoke_test", "report_write_failed", ex);
                return 1;
            }
            return ok ? 0 : 1;
        }
    }

    // ---------------------------------------------------------------------
    // Entry point
    // ---------------------------------------------------------------------
    internal static class Program
    {
        private static Assembly ResolveRuntimeAssembly(object sender, ResolveEventArgs args)
        {
            try
            {
                AssemblyName requested = new AssemblyName(args.Name);
                if (requested.Name == "Microsoft.Web.WebView2.Core"
                    || requested.Name == "Microsoft.Web.WebView2.WinForms")
                {
                    string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                    string candidate = Path.Combine(
                        Path.Combine(baseDir, HostBuildInfo.RuntimeDirName),
                        requested.Name + ".dll");
                    if (File.Exists(candidate))
                    {
                        return Assembly.LoadFrom(candidate);
                    }
                }
            }
            catch
            {
                // Fall back to the default assembly probing rules.
            }
            return null;
        }

        [STAThread]
        private static int Main(string[] args)
        {
            // WebView2 managed assemblies live in desktop-runtime/ next to the
            // executable rather than in the application base directory.
            AppDomain.CurrentDomain.AssemblyResolve += ResolveRuntimeAssembly;
            HostOptions options = HostOptions.Parse(args);
            string root = SmokeRunner.ResolveRoot(options);
            HostLog.Configure(root);

            if (options.ParseError == "__help__")
            {
                string help = "QSmith Studio 桌面宿主\n\n常用参数：\n  --root <目录>        指定项目根目录\n  --self-test          无界面自检（写出 host-self-test.json）\n  --smoke-test         无界面协议冒烟测试（写出 host-smoke.json）\n  --smoke-report <文件> 指定测试报告路径\n";
                if (!options.SmokeTest && !options.SelfTest && Environment.UserInteractive)
                {
                    try
                    {
                        Application.EnableVisualStyles();
                        Application.SetCompatibleTextRenderingDefault(false);
                    }
                    catch
                    {
                    }
                    MessageBox.Show(help, HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
                return 0;
            }
            if (!string.IsNullOrEmpty(options.ParseError))
            {
                if (options.SmokeTest || options.SelfTest)
                {
                    HostLog.Write("startup", "argument_error", null);
                    return 2;
                }
                try
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                }
                catch
                {
                }
                MessageBox.Show("参数错误：" + options.ParseError, HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }

            if (options.SmokeTest)
            {
                return SmokeRunner.RunSmokeTest(options, root);
            }
            if (options.SelfTest)
            {
                return SmokeRunner.RunSelfTest(options, root);
            }

            if (!HostBuildInfo.DevBuild && (!string.IsNullOrEmpty(options.DevUrl) || options.DevTools))
            {
                HostLog.Write("startup", "dev_option_rejected", null);
                try
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                }
                catch
                {
                }
                MessageBox.Show("发布版本不支持开发参数（--dev-url / --devtools）。", HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }

            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += delegate(object sender, ThreadExceptionEventArgs e)
            {
                HostLog.WriteException("ui", "thread_exception", e.Exception);
                try
                {
                    MessageBox.Show("应用遇到异常。\n日志：" + HostLog.LogPath, HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                catch
                {
                }
            };
            AppDomain.CurrentDomain.UnhandledException += delegate(object sender, UnhandledExceptionEventArgs e)
            {
                HostLog.WriteException("ui", "unhandled_exception", e.ExceptionObject as Exception);
            };

            try
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
            }
            catch
            {
            }

            // Runtime check happens before starting the sidecar so no service
            // is started when the native window cannot be shown.
            string runtimeVersion;
            string runtimeDetail;
            bool runtimeOk = SmokeRunner.CheckRuntime(out runtimeVersion, out runtimeDetail);
            if (!runtimeOk)
            {
                if (runtimeDetail == "missing-loader")
                {
                    MessageBox.Show("缺少桌面运行文件 desktop-runtime/WebView2Loader.dll，请重新解压完整程序包。\n日志：" + HostLog.LogPath,
                        HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                if (runtimeDetail == "missing-runtime")
                {
                    HostLog.Write("startup", "runtime_missing", null);
                    DialogResult fallback = MessageBox.Show(
                        "未检测到 Microsoft Edge WebView2 Runtime，无法显示桌面窗口。\n\n"
                        + "可以使用浏览器方式打开（旧版启动器），或先安装 WebView2 Runtime 后重新打开。\n\n"
                        + "是否使用浏览器方式打开？",
                        HostBuildInfo.ProductName, MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
                    if (fallback == DialogResult.Yes)
                    {
                        StartBrowserFallback(root, options);
                        return 0;
                    }
                    return 1;
                }
                HostLog.Write("startup", "runtime_error", runtimeDetail);
                MessageBox.Show("WebView2 Runtime 检查失败（" + runtimeDetail + "）。\n日志：" + HostLog.LogPath,
                    HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            HostLog.Write("startup", "runtime_ok", "version=" + runtimeVersion);

            bool devMode = !string.IsNullOrEmpty(options.DevUrl);
            SingleInstance single = new SingleInstance();
            string mutexName;
            bool createdNew = false;
            try
            {
                createdNew = single.TryAcquire(root, devMode, out mutexName);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("startup", "mutex_failed", ex);
                MessageBox.Show("无法初始化单实例检查：" + ex.GetType().Name + "\n日志：" + HostLog.LogPath,
                    HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            if (!createdNew)
            {
                single.SignalExisting();
                single.Dispose();
                return 0;
            }

            DesktopLock desktopLock = null;
            if (!devMode)
            {
                desktopLock = new DesktopLock();
                if (!desktopLock.TryAcquire(root))
                {
                    HostLog.Write("startup", "desktop_lock_busy", null);
                    MessageBox.Show("另一个 QSmith Studio 窗口正在运行或正在关闭，请稍后重试。\n日志：" + HostLog.LogPath,
                        HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    desktopLock.Dispose();
                    single.Dispose();
                    return 1;
                }
            }

            MainForm form = new MainForm(options, root, single, desktopLock);
            try
            {
                Application.Run(form);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("ui", "run_exception", ex);
                try
                {
                    if (desktopLock != null) desktopLock.Dispose();
                }
                catch
                {
                }
                try { single.Dispose(); } catch { }
                MessageBox.Show("应用异常退出：" + ex.GetType().Name + "\n日志：" + HostLog.LogPath,
                    HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            return 0;
        }

        private static void StartBrowserFallback(string root, HostOptions options)
        {
            try
            {
                if (!string.IsNullOrEmpty(options.DevUrl))
                {
                    ProcessStartInfo info = new ProcessStartInfo(options.DevUrl);
                    info.UseShellExecute = true;
                    Process.Start(info);
                    return;
                }
                string launcher = Path.Combine(root, "启动题库系统.bat");
                if (File.Exists(launcher))
                {
                    HostLog.Write("startup", "browser_fallback", "bat");
                    ProcessStartInfo info = new ProcessStartInfo(launcher);
                    info.WorkingDirectory = root;
                    info.UseShellExecute = true;
                    Process.Start(info);
                    return;
                }
                HostLog.Write("startup", "browser_fallback_missing", null);
                MessageBox.Show("未找到“启动题库系统.bat”，请重新解压完整程序包。", HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            catch (Exception ex)
            {
                HostLog.WriteException("startup", "browser_fallback_failed", ex);
                MessageBox.Show("无法启动浏览器回退方式。\n日志：" + HostLog.LogPath, HostBuildInfo.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }
}

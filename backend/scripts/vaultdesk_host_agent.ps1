param(
    [string]$VaultOSUrl = "__VAULTOS_BASE_URL__",
    [switch]$Once
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($VaultOSUrl) -or $VaultOSUrl -eq "__VAULTOS_BASE_URL__") {
    $VaultOSUrl = "http://127.0.0.1:8480"
}

$csharp = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.WebSockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public sealed class VaultOSDeskHost
{
    public sealed class DisplayRec
    {
        public string id;
        public string name;
        public bool is_primary;
        public int left;
        public int top;
        public int right;
        public int bottom;
        public int pixel_width;
        public int pixel_height;
        public double scale_factor;
        public int refresh_hz;

        public Dictionary<string, object> ToDict()
        {
            var bounds = new Dictionary<string, object>
            {
                { "x", left },
                { "y", top },
                { "width", pixel_width },
                { "height", pixel_height }
            };
            return new Dictionary<string, object>
            {
                { "id", id },
                { "name", name },
                { "is_primary", is_primary },
                { "left", left },
                { "top", top },
                { "right", right },
                { "bottom", bottom },
                { "pixel_width", pixel_width },
                { "pixel_height", pixel_height },
                { "scale_factor", scale_factor },
                { "refresh_hz", refresh_hz },
                { "bounds", bounds }
            };
        }
    }

    // ---- Win32 Interop ----
    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int nIndex);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool EnumDisplaySettingsW(string lpszDeviceName, int iModeNum, ref DEVMODE lpDevMode);

    [DllImport("user32.dll")]
    private static extern bool GetCursorInfo(ref CURSORINFO pci);

    [DllImport("user32.dll")]
    private static extern bool GetIconInfo(IntPtr hIcon, out ICONINFO piconinfo);

    [DllImport("user32.dll")]
    private static extern bool DrawIconEx(IntPtr hdc, int xLeft, int yTop, IntPtr hIcon, int cxWidth, int cyHeight, int istepIfAniCur, IntPtr hbrFlickerFreeDraw, int diFlags);

    [DllImport("gdi32.dll")]
    private static extern bool DeleteObject(IntPtr hObject);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

    private const int ENUM_CURRENT_SETTINGS = -1;
    private const int SM_XVIRTUALSCREEN = 76;
    private const int SM_YVIRTUALSCREEN = 77;
    private const int SM_CXVIRTUALSCREEN = 78;
    private const int SM_CYVIRTUALSCREEN = 79;
    private const int CURSOR_SHOWING = 0x00000001;
    private const int DI_NORMAL = 0x0003;

    private const uint INPUT_MOUSE = 0;
    private const uint INPUT_KEYBOARD = 1;
    private const uint MOUSEEVENTF_MOVE = 0x0001;
    private const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    private const uint MOUSEEVENTF_LEFTUP = 0x0004;
    private const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
    private const uint MOUSEEVENTF_RIGHTUP = 0x0010;
    private const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
    private const uint MOUSEEVENTF_MIDDLEUP = 0x0040;
    private const uint MOUSEEVENTF_XDOWN = 0x0080;
    private const uint MOUSEEVENTF_XUP = 0x0100;
    private const uint MOUSEEVENTF_WHEEL = 0x0800;
    private const uint MOUSEEVENTF_HWHEEL = 0x01000;
    private const uint MOUSEEVENTF_VIRTUALDESK = 0x4000;
    private const uint MOUSEEVENTF_ABSOLUTE = 0x8000;

    private const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
    private const uint KEYEVENTF_KEYUP = 0x0002;
    private const uint KEYEVENTF_UNICODE = 0x0004;
    private const uint KEYEVENTF_SCANCODE = 0x0008;

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int x; public int y; }

    [StructLayout(LayoutKind.Sequential)]
    private struct CURSORINFO
    {
        public int cbSize;
        public int flags;
        public IntPtr hCursor;
        public POINT ptScreenPos;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ICONINFO
    {
        public bool fIcon;
        public int xHotspot;
        public int yHotspot;
        public IntPtr hbmMask;
        public IntPtr hbmColor;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DEVMODE
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string dmDeviceName;
        public short dmSpecVersion;
        public short dmDriverVersion;
        public short dmSize;
        public short dmDriverExtra;
        public int dmFields;
        public int dmPositionX;
        public int dmPositionY;
        public int dmDisplayOrientation;
        public int dmDisplayFixedOutput;
        public short dmColor;
        public short dmDuplex;
        public short dmYResolution;
        public short dmTTOption;
        public short dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string dmFormName;
        public short dmLogPixels;
        public int dmBitsPerPel;
        public int dmPelsWidth;
        public int dmPelsHeight;
        public int dmDisplayFlags;
        public int dmDisplayFrequency;
        public int dmICMMethod;
        public int dmICMIntent;
        public int dmMediaType;
        public int dmDitherType;
        public int dmReserved1;
        public int dmReserved2;
        public int dmPanningWidth;
        public int dmPanningHeight;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct INPUT
    {
        public uint type;
        public InputUnion U;
    }

    [StructLayout(LayoutKind.Explicit)]
    private struct InputUnion
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
        [FieldOffset(0)] public HARDWAREINPUT hi;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MOUSEINPUT
    {
        public int dx;
        public int dy;
        public uint mouseData;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct KEYBDINPUT
    {
        public ushort wVk;
        public ushort wScan;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct HARDWAREINPUT
    {
        public uint uMsg;
        public ushort wParamL;
        public ushort wParamH;
    }

    // ---- Runtime State ----
    private readonly JavaScriptSerializer _json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
    private readonly ImageCodecInfo _jpegCodec;
    private readonly object _inputLock = new object();
    private readonly HashSet<ushort> _pressedKeys = new HashSet<ushort>();
    private readonly HashSet<byte> _pressedButtons = new HashSet<byte>();
    private uint _lastInputSeq = 0;
    private bool _hasInputSeq = false;

    private readonly SemaphoreSlim _wsSendLock = new SemaphoreSlim(1, 1);
    private volatile bool _streaming = false;
    private volatile bool _viewOnly = false;
    private volatile bool _showCursor = true;
    private volatile bool _forceKeyframe = true;
    private volatile int _fps = 24;
    private volatile int _maxW = 1920;
    private volatile int _maxH = 1080;
    private volatile int _quality = 72;
    private int _inFlight = 0;
    private readonly AutoResetEvent _creditEvent = new AutoResetEvent(true);
    private DisplayRec _activeDisplay;
    private List<DisplayRec> _displays = new List<DisplayRec>();

    public VaultOSDeskHost()
    {
        try
        {
            // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            if (!SetProcessDpiAwarenessContext(new IntPtr(-4)))
            {
                SetProcessDPIAware();
            }
        }
        catch
        {
            try { SetProcessDPIAware(); } catch { }
        }

        _jpegCodec = ImageCodecInfo.GetImageEncoders().First(c => c.MimeType == "image/jpeg");
        _displays = EnumDisplays();
        _activeDisplay = _displays[0];
    }

    public List<DisplayRec> EnumDisplays()
    {
        var list = new List<DisplayRec>();
        var screens = Screen.AllScreens;
        int idx = 1;
        foreach (var s in screens)
        {
            int hz = 60;
            try
            {
                var dm = new DEVMODE();
                dm.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE));
                if (EnumDisplaySettingsW(s.DeviceName, ENUM_CURRENT_SETTINGS, ref dm) && dm.dmDisplayFrequency > 0)
                {
                    hz = dm.dmDisplayFrequency;
                }
            }
            catch { }

            string shortId = s.DeviceName.Replace("\\\\.\\", "");
            if (string.IsNullOrWhiteSpace(shortId)) shortId = "DISPLAY" + idx;
            list.Add(new DisplayRec
            {
                id = shortId,
                name = s.Primary ? ("Primary (" + s.Bounds.Width + "x" + s.Bounds.Height + ")") : ("Display " + idx + " (" + s.Bounds.Width + "x" + s.Bounds.Height + ")"),
                is_primary = s.Primary,
                left = s.Bounds.Left,
                top = s.Bounds.Top,
                right = s.Bounds.Right,
                bottom = s.Bounds.Bottom,
                pixel_width = Math.Max(1, s.Bounds.Width),
                pixel_height = Math.Max(1, s.Bounds.Height),
                scale_factor = 1.0,
                refresh_hz = hz
            });
            idx++;
        }

        if (list.Count == 0)
        {
            list.Add(new DisplayRec
            {
                id = "DISPLAY1",
                name = "Primary (1920x1080)",
                is_primary = true,
                left = 0,
                top = 0,
                right = 1920,
                bottom = 1080,
                pixel_width = 1920,
                pixel_height = 1080,
                scale_factor = 1.0,
                refresh_hz = 60
            });
        }
        return list.OrderByDescending(d => d.is_primary).ThenBy(d => d.id).ToList();
    }

    private DisplayRec FindDisplay(string displayId)
    {
        _displays = EnumDisplays();
        if (!string.IsNullOrWhiteSpace(displayId))
        {
            var found = _displays.FirstOrDefault(d => string.Equals(d.id, displayId, StringComparison.OrdinalIgnoreCase));
            if (found != null) return found;
        }
        return _displays[0];
    }

    public byte[] CaptureFramePacket(DisplayRec disp, int maxW, int maxH, int quality, bool showCursor, uint seq, out string digest, out int outW, out int outH, out int encodeMs)
    {
        var sw = Stopwatch.StartNew();
        int srcW = Math.Max(1, disp.pixel_width);
        int srcH = Math.Max(1, disp.pixel_height);

        using (var rawBmp = new Bitmap(srcW, srcH, PixelFormat.Format24bppRgb))
        {
            using (var g = Graphics.FromImage(rawBmp))
            {
                g.CopyFromScreen(disp.left, disp.top, 0, 0, new Size(srcW, srcH), CopyPixelOperation.SourceCopy);
                if (showCursor)
                {
                    try
                    {
                        var ci = new CURSORINFO { cbSize = Marshal.SizeOf(typeof(CURSORINFO)) };
                        if (GetCursorInfo(ref ci) && (ci.flags & CURSOR_SHOWING) != 0 && ci.hCursor != IntPtr.Zero)
                        {
                            int cx = ci.ptScreenPos.x - disp.left;
                            int cy = ci.ptScreenPos.y - disp.top;
                            if (cx >= -32 && cy >= -32 && cx < srcW + 32 && cy < srcH + 32)
                            {
                                int hx = 0, hy = 0;
                                ICONINFO ii;
                                if (GetIconInfo(ci.hCursor, out ii))
                                {
                                    hx = ii.xHotspot;
                                    hy = ii.yHotspot;
                                    if (ii.hbmMask != IntPtr.Zero) DeleteObject(ii.hbmMask);
                                    if (ii.hbmColor != IntPtr.Zero) DeleteObject(ii.hbmColor);
                                }
                                IntPtr hdc = g.GetHdc();
                                try
                                {
                                    DrawIconEx(hdc, cx - hx, cy - hy, ci.hCursor, 0, 0, 0, IntPtr.Zero, DI_NORMAL);
                                }
                                finally
                                {
                                    g.ReleaseHdc(hdc);
                                }
                            }
                        }
                    }
                    catch { }
                }
            }

            Bitmap targetBmp = rawBmp;
            bool disposeTarget = false;
            outW = srcW;
            outH = srcH;
            if (srcW > maxW || srcH > maxH)
            {
                double scale = Math.Min((double)maxW / srcW, (double)maxH / srcH);
                outW = Math.Max(2, (int)Math.Round(srcW * scale));
                outH = Math.Max(2, (int)Math.Round(srcH * scale));
                targetBmp = new Bitmap(outW, outH, PixelFormat.Format24bppRgb);
                disposeTarget = true;
                using (var sg = Graphics.FromImage(targetBmp))
                {
                    sg.InterpolationMode = InterpolationMode.Bilinear;
                    sg.CompositingQuality = CompositingQuality.HighSpeed;
                    sg.DrawImage(rawBmp, 0, 0, outW, outH);
                }
            }

            try
            {
                using (var ms = new MemoryStream())
                {
                    var ep = new EncoderParameters(1);
                    ep.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, (long)Math.Max(25, Math.Min(95, quality)));
                    targetBmp.Save(ms, _jpegCodec, ep);
                    byte[] jpeg = ms.ToArray();
                    sw.Stop();
                    encodeMs = (int)Math.Max(1, sw.ElapsedMilliseconds);

                    using (var md5 = MD5.Create())
                    {
                        digest = BitConverter.ToString(md5.ComputeHash(jpeg));
                    }

                    byte[] packet = new byte[15 + jpeg.Length];
                    packet[0] = (byte)'V';
                    packet[1] = (byte)'D';
                    packet[2] = 0x01; // VaultDesk frame protocol v1
                    BitConverter.GetBytes((ushort)outW).CopyTo(packet, 3);
                    BitConverter.GetBytes((ushort)outH).CopyTo(packet, 5);
                    BitConverter.GetBytes(seq).CopyTo(packet, 7);
                    BitConverter.GetBytes((uint)encodeMs).CopyTo(packet, 11);
                    Buffer.BlockCopy(jpeg, 0, packet, 15, jpeg.Length);
                    return packet;
                }
            }
            finally
            {
                if (disposeTarget) targetBmp.Dispose();
            }
        }
    }

    // ---- Input Injection ----
    private bool CheckSeq(uint seq)
    {
        if (!_hasInputSeq)
        {
            _hasInputSeq = true;
            _lastInputSeq = seq;
            return true;
        }
        int diff = unchecked((int)(seq - _lastInputSeq));
        if (diff <= 0) return false;
        _lastInputSeq = seq;
        return true;
    }

    private void MapNormToVirtual(float nx, float ny, out int vx, out int vy)
    {
        var disp = _activeDisplay ?? _displays[0];
        float cx = Math.Max(0f, Math.Min(1f, nx));
        float cy = Math.Max(0f, Math.Min(1f, ny));
        int px = disp.left + (int)Math.Round(cx * Math.Max(1, disp.pixel_width - 1));
        int py = disp.top + (int)Math.Round(cy * Math.Max(1, disp.pixel_height - 1));

        int vLeft = GetSystemMetrics(SM_XVIRTUALSCREEN);
        int vTop = GetSystemMetrics(SM_YVIRTUALSCREEN);
        int vWidth = Math.Max(1, GetSystemMetrics(SM_CXVIRTUALSCREEN));
        int vHeight = Math.Max(1, GetSystemMetrics(SM_CYVIRTUALSCREEN));

        vx = (int)Math.Round(((px - vLeft) * 65535.0) / Math.Max(1, vWidth - 1));
        vy = (int)Math.Round(((py - vTop) * 65535.0) / Math.Max(1, vHeight - 1));
        vx = Math.Max(0, Math.Min(65535, vx));
        vy = Math.Max(0, Math.Min(65535, vy));
    }

    private void SendMouse(int dx, int dy, uint flags, uint mouseData)
    {
        var inp = new INPUT
        {
            type = INPUT_MOUSE,
            U = new InputUnion
            {
                mi = new MOUSEINPUT { dx = dx, dy = dy, dwFlags = flags, mouseData = mouseData }
            }
        };
        SendInput(1, new[] { inp }, Marshal.SizeOf(typeof(INPUT)));
    }

    private void SendKeyScan(ushort scancode, bool down)
    {
        uint flags = KEYEVENTF_SCANCODE;
        if ((scancode & 0x80) != 0) flags |= KEYEVENTF_EXTENDEDKEY;
        if (!down) flags |= KEYEVENTF_KEYUP;
        var inp = new INPUT
        {
            type = INPUT_KEYBOARD,
            U = new InputUnion
            {
                ki = new KEYBDINPUT { wVk = 0, wScan = (ushort)(scancode & 0x7F), dwFlags = flags }
            }
        };
        SendInput(1, new[] { inp }, Marshal.SizeOf(typeof(INPUT)));
    }

    private static readonly ushort[] _letterScans = new ushort[] {
        0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17, 0x24, 0x25, 0x26, 0x32,
        0x31, 0x18, 0x19, 0x10, 0x13, 0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C
    };
    private static readonly ushort[] _numpadDigitScans = new ushort[] { 0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49 };
    private static readonly ushort[] _funcScans = new ushort[] {
        0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44, 0x57, 0x58,
        0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0x76
    };
    private static readonly Dictionary<string, ushort> _namedScans = new Dictionary<string, ushort> {
        {"Escape",0x01},{"Minus",0x0C},{"Equal",0x0D},{"Backspace",0x0E},{"Tab",0x0F},
        {"BracketLeft",0x1A},{"BracketRight",0x1B},{"Enter",0x1C},{"ControlLeft",0x1D},
        {"Semicolon",0x27},{"Quote",0x28},{"Backquote",0x29},{"ShiftLeft",0x2A},{"Backslash",0x2B},
        {"IntlHash",0x2B},{"Comma",0x33},{"Period",0x34},{"Slash",0x35},{"ShiftRight",0x36},
        {"NumpadMultiply",0x37},{"AltLeft",0x38},{"Space",0x39},{"CapsLock",0x3A},{"Pause",0x45},
        {"ScrollLock",0x46},{"NumpadSubtract",0x4A},{"NumpadAdd",0x4E},{"NumpadDecimal",0x53},
        {"IntlBackslash",0x56},{"NumpadEqual",0x59},{"MediaTrackPrevious",0x90},{"MediaTrackNext",0x99},
        {"NumpadEnter",0x9C},{"ControlRight",0x9D},{"AudioVolumeMute",0xA0},{"MediaPlayPause",0xA2},
        {"MediaStop",0xA4},{"AudioVolumeDown",0xAE},{"AudioVolumeUp",0xB0},{"NumpadDivide",0xB5},
        {"PrintScreen",0xB7},{"AltRight",0xB8},{"NumLock",0xC5},{"Home",0xC7},{"ArrowUp",0xC8},
        {"PageUp",0xC9},{"ArrowLeft",0xCB},{"ArrowRight",0xCD},{"End",0xCF},{"ArrowDown",0xD0},
        {"PageDown",0xD1},{"Insert",0xD2},{"Delete",0xD3},{"MetaLeft",0xDB},{"MetaRight",0xDC},
        {"ContextMenu",0xDD}
    };

    private static ushort ScanCodeForDom(string code)
    {
        if (string.IsNullOrEmpty(code)) return 0;
        if (code.Length == 4 && code.StartsWith("Key") && code[3] >= 'A' && code[3] <= 'Z')
            return _letterScans[code[3] - 'A'];
        if (code.Length == 6 && code.StartsWith("Digit") && code[5] >= '0' && code[5] <= '9')
            return code[5] == '0' ? (ushort)0x0B : (ushort)(0x02 + (code[5] - '1'));
        if (code.Length == 7 && code.StartsWith("Numpad") && code[6] >= '0' && code[6] <= '9')
            return _numpadDigitScans[code[6] - '0'];
        if (code.Length >= 2 && code.Length <= 3 && code[0] == 'F')
        {
            int n;
            if (int.TryParse(code.Substring(1), out n) && n >= 1 && n <= 24)
                return _funcScans[n - 1];
        }
        ushort sc;
        return _namedScans.TryGetValue(code, out sc) ? sc : (ushort)0;
    }

    public void ReceiveBinaryInput(byte[] data)
    {
        // VaultDesk v1 binary input protocol: ver(0x01), op(0x10..0x15), little-endian.
        if (_viewOnly || data == null || data.Length < 5 || data[0] != 0x01) return;
        lock (_inputLock)
        {
            byte op = data[1];
            if (op == 0x10 && data.Length == 11)
            {
                // VD_OP_POINTER_MOVE: <BBBHHI (ver, op, mods, nx_u16, ny_u16, seq)
                float nx = BitConverter.ToUInt16(data, 3) / 65535.0f;
                float ny = BitConverter.ToUInt16(data, 5) / 65535.0f;
                uint seq = BitConverter.ToUInt32(data, 7);
                if (!CheckSeq(seq)) return;
                int vx, vy;
                MapNormToVirtual(nx, ny, out vx, out vy);
                SendMouse(vx, vy, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0);
            }
            else if ((op == 0x11 || op == 0x12) && data.Length == 12)
            {
                // VD_OP_POINTER_DOWN (0x11) / VD_OP_POINTER_UP (0x12): <BBBBHHI
                bool down = op == 0x11;
                byte btn = data[3];
                float nx = BitConverter.ToUInt16(data, 4) / 65535.0f;
                float ny = BitConverter.ToUInt16(data, 6) / 65535.0f;
                uint seq = BitConverter.ToUInt32(data, 8);
                if (!CheckSeq(seq)) return;
                int vx, vy;
                MapNormToVirtual(nx, ny, out vx, out vy);
                uint flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
                uint mdata = 0;
                if (btn == 0) flags |= down ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP;
                else if (btn == 1) flags |= down ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP;
                else if (btn == 2) flags |= down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP;
                else if (btn == 3) { flags |= down ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP; mdata = 1; }
                else if (btn == 4) { flags |= down ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP; mdata = 2; }
                else return;

                if (down) _pressedButtons.Add(btn);
                else _pressedButtons.Remove(btn);
                SendMouse(vx, vy, flags, mdata);
            }
            else if (op == 0x13 && data.Length == 16)
            {
                // VD_OP_SCROLL: <BBBBHHff (ver, op, mods, flags, nx_u16, ny_u16, dx_f32, dy_f32)
                float dxF = BitConverter.ToSingle(data, 8);
                float dyF = BitConverter.ToSingle(data, 12);
                if (float.IsNaN(dxF) || float.IsInfinity(dxF) || float.IsNaN(dyF) || float.IsInfinity(dyF)) return;
                int dy = Math.Max(-2400, Math.Min(2400, (int)Math.Round(-dyF)));
                int dx = Math.Max(-2400, Math.Min(2400, (int)Math.Round(dxF)));
                if (dy != 0) SendMouse(0, 0, MOUSEEVENTF_WHEEL, unchecked((uint)dy));
                if (dx != 0) SendMouse(0, 0, MOUSEEVENTF_HWHEEL, unchecked((uint)dx));
            }
            else if ((op == 0x14 || op == 0x15) && data.Length >= 5)
            {
                // VD_OP_KEY_DOWN (0x14) / VD_OP_KEY_UP (0x15): <BBBBB + ascii DOM code
                bool down = op == 0x14;
                int codeLen = data[4];
                if (codeLen <= 0 || data.Length != 5 + codeLen) return;
                string domCode = Encoding.ASCII.GetString(data, 5, codeLen);
                ushort sc = ScanCodeForDom(domCode);
                if (sc == 0) return;
                if (down) _pressedKeys.Add(sc);
                else _pressedKeys.Remove(sc);
                SendKeyScan(sc, down);
            }
        }
    }

    public void TypeUnicode(string text)
    {
        if (_viewOnly || string.IsNullOrEmpty(text)) return;
        lock (_inputLock)
        {
            foreach (char ch in text)
            {
                var down = new INPUT
                {
                    type = INPUT_KEYBOARD,
                    U = new InputUnion { ki = new KEYBDINPUT { wVk = 0, wScan = ch, dwFlags = KEYEVENTF_UNICODE } }
                };
                var up = new INPUT
                {
                    type = INPUT_KEYBOARD,
                    U = new InputUnion { ki = new KEYBDINPUT { wVk = 0, wScan = ch, dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP } }
                };
                SendInput(2, new[] { down, up }, Marshal.SizeOf(typeof(INPUT)));
            }
        }
    }

    public void ReleaseAll()
    {
        lock (_inputLock)
        {
            foreach (var sc in _pressedKeys.ToArray())
            {
                SendKeyScan(sc, false);
            }
            _pressedKeys.Clear();
            foreach (var btn in _pressedButtons.ToArray())
            {
                uint flags = 0;
                uint mdata = 0;
                if (btn == 0) flags = MOUSEEVENTF_LEFTUP;
                else if (btn == 1) flags = MOUSEEVENTF_MIDDLEUP;
                else if (btn == 2) flags = MOUSEEVENTF_RIGHTUP;
                else if (btn == 3) { flags = MOUSEEVENTF_XUP; mdata = 1; }
                else if (btn == 4) { flags = MOUSEEVENTF_XUP; mdata = 2; }
                if (flags != 0) SendMouse(0, 0, flags, mdata);
            }
            _pressedButtons.Clear();
        }
    }

    // ---- Clipboard & File Drop ----
    private static string GetClipboardSta()
    {
        string result = "";
        var t = new Thread(() =>
        {
            try
            {
                if (Clipboard.ContainsText()) result = Clipboard.GetText() ?? "";
            }
            catch { }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        t.Join(3000);
        return result.Length > 262144 ? result.Substring(0, 262144) : result;
    }

    private static void SetClipboardSta(string text)
    {
        Exception err = null;
        var t = new Thread(() =>
        {
            try { Clipboard.SetText(text ?? ""); }
            catch (Exception ex) { err = ex; }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        if (!t.Join(3000)) throw new TimeoutException("Clipboard thread timed out.");
        if (err != null) throw err;
    }

    private static Dictionary<string, object> SaveDroppedFile(string rawName, string destination, string dataB64)
    {
        string baseName = Path.GetFileName((rawName ?? "drop.bin").Replace('\\', '/')).Trim();
        string safe = Regex.Replace(baseName, @"[<>:""/\\|?*\x00-\x1f]", "_").Trim('.', ' ');
        if (string.IsNullOrWhiteSpace(safe) || safe == "." || safe == "..") safe = "drop-" + Guid.NewGuid().ToString("N").Substring(0, 8) + ".bin";
        if (safe.Length > 180) safe = safe.Substring(0, 180);

        string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string folder = string.Equals(destination, "desktop", StringComparison.OrdinalIgnoreCase)
            ? Path.Combine(userProfile, "Desktop")
            : Path.Combine(userProfile, "Downloads");
        Directory.CreateDirectory(folder);

        string dest = Path.Combine(folder, safe);
        if (File.Exists(dest))
        {
            string stem = Path.GetFileNameWithoutExtension(dest);
            string ext = Path.GetExtension(dest);
            dest = Path.Combine(folder, stem + "-" + Guid.NewGuid().ToString("N").Substring(0, 6) + ext);
        }

        byte[] bytes = Convert.FromBase64String(dataB64 ?? "");
        string tmp = dest + ".part";
        File.WriteAllBytes(tmp, bytes);
        if (File.Exists(dest)) File.Delete(dest);
        File.Move(tmp, dest);

        return new Dictionary<string, object>
        {
            { "name", Path.GetFileName(dest) },
            { "destination", string.Equals(destination, "desktop", StringComparison.OrdinalIgnoreCase) ? "desktop" : "downloads" },
            { "path", dest },
            { "size_bytes", bytes.Length }
        };
    }

    // ---- WebSocket Helpers ----
    private async Task SendJsonAsync(ClientWebSocket ws, Dictionary<string, object> obj, CancellationToken ct)
    {
        byte[] payload = Encoding.UTF8.GetBytes(_json.Serialize(obj));
        await _wsSendLock.WaitAsync(ct);
        try
        {
            if (ws.State == WebSocketState.Open)
            {
                await ws.SendAsync(new ArraySegment<byte>(payload), WebSocketMessageType.Text, true, ct);
            }
        }
        finally
        {
            _wsSendLock.Release();
        }
    }

    private async Task SendBytesAsync(ClientWebSocket ws, byte[] payload, CancellationToken ct)
    {
        await _wsSendLock.WaitAsync(ct);
        try
        {
            if (ws.State == WebSocketState.Open)
            {
                await ws.SendAsync(new ArraySegment<byte>(payload), WebSocketMessageType.Binary, true, ct);
            }
        }
        finally
        {
            _wsSendLock.Release();
        }
    }

    private static int GetInt(Dictionary<string, object> d, string key, int fallback)
    {
        object v;
        if (d.TryGetValue(key, out v) && v != null)
        {
            try { return Convert.ToInt32(v); } catch { }
        }
        return fallback;
    }

    private static bool GetBool(Dictionary<string, object> d, string key, bool fallback)
    {
        object v;
        if (d.TryGetValue(key, out v) && v != null)
        {
            try { return Convert.ToBoolean(v); } catch { }
        }
        return fallback;
    }

    private static string GetStr(Dictionary<string, object> d, string key, string fallback)
    {
        object v;
        if (d.TryGetValue(key, out v) && v != null) return v.ToString();
        return fallback;
    }

    public string RunSmokeOnce()
    {
        string digest;
        int w, h, encMs;
        byte[] pkt = CaptureFramePacket(_activeDisplay, 1280, 720, 70, true, 1, out digest, out w, out h, out encMs);
        var summary = new Dictionary<string, object>
        {
            { "ok", true },
            { "hostname", Environment.MachineName },
            { "display_count", _displays.Count },
            { "primary_display", _activeDisplay.ToDict() },
            { "packet_bytes", pkt.Length },
            { "jpeg_bytes", Math.Max(0, pkt.Length - 15) },
            { "width", w },
            { "height", h },
            { "encode_ms", encMs }
        };
        return _json.Serialize(summary);
    }

    public void RunForever(string baseUrl)
    {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        string clean = (baseUrl ?? "http://127.0.0.1:8480").Trim().TrimEnd('/');
        string wsUrl = clean.StartsWith("https://", StringComparison.OrdinalIgnoreCase)
            ? ("wss://" + clean.Substring(8) + "/api/desk/agent/ws")
            : (clean.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                ? ("ws://" + clean.Substring(7) + "/api/desk/agent/ws")
                : ("wss://" + clean + "/api/desk/agent/ws"));

        string hostName = Environment.MachineName;
        string nodeId = hostName.ToLowerInvariant();

        while (true)
        {
            using (var ws = new ClientWebSocket())
            using (var cts = new CancellationTokenSource())
            {
                try
                {
                    ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                    ws.Options.Proxy = null;
                    ws.Options.SetRequestHeader("Origin", clean);
                    ws.ConnectAsync(new Uri(wsUrl), cts.Token).GetAwaiter().GetResult();

                    _displays = EnumDisplays();
                    _activeDisplay = _displays[0];
                    _streaming = false;
                    Interlocked.Exchange(ref _inFlight, 0);

                    var hello = new Dictionary<string, object>
                    {
                        { "type", "hello" },
                        { "hostname", hostName },
                        { "node_id", nodeId },
                        { "os", "windows" },
                        { "displays", _displays.Select(d => d.ToDict()).ToList() }
                    };
                    SendJsonAsync(ws, hello, cts.Token).GetAwaiter().GetResult();

                    var captureTask = Task.Run(() => CaptureLoop(ws, cts.Token));
                    ReceiveLoop(ws, cts.Token).GetAwaiter().GetResult();

                    _streaming = false;
                    cts.Cancel();
                    _creditEvent.Set();
                    try { captureTask.Wait(1500); } catch { }
                }
                catch
                {
                    // Reconnect after backoff
                }
                finally
                {
                    _streaming = false;
                    ReleaseAll();
                }
            }
            Thread.Sleep(5000);
        }
    }

    private void CaptureLoop(ClientWebSocket ws, CancellationToken ct)
    {
        uint seq = 0;
        string lastDigest = "";
        var lastSent = Stopwatch.StartNew();

        while (!ct.IsCancellationRequested && ws.State == WebSocketState.Open)
        {
            if (!_streaming)
            {
                Thread.Sleep(50);
                continue;
            }

            if (Volatile.Read(ref _inFlight) >= 2)
            {
                _creditEvent.WaitOne(250);
                continue;
            }

            var disp = _activeDisplay ?? _displays[0];
            int fps = Math.Max(5, Math.Min(60, _fps));
            int frameMs = Math.Max(16, 1000 / fps);
            var frameStart = Stopwatch.StartNew();

            try
            {
                string digest;
                int fw, fh, encMs;
                seq++;
                byte[] pkt = CaptureFramePacket(disp, _maxW, _maxH, _quality, _showCursor, seq, out digest, out fw, out fh, out encMs);
                bool force = _forceKeyframe;
                if (force) _forceKeyframe = false;

                if (!force && digest == lastDigest && lastSent.ElapsedMilliseconds < 3000)
                {
                    Thread.Sleep(Math.Min(45, frameMs));
                    continue;
                }

                SendBytesAsync(ws, pkt, ct).GetAwaiter().GetResult();
                Interlocked.Increment(ref _inFlight);
                lastDigest = digest;
                lastSent.Restart();
            }
            catch
            {
                if (ws.State != WebSocketState.Open) break;
                Thread.Sleep(150);
            }

            int sleepMs = frameMs - (int)frameStart.ElapsedMilliseconds;
            if (sleepMs > 2) Thread.Sleep(sleepMs);
        }
    }

    private async Task ReceiveLoop(ClientWebSocket ws, CancellationToken ct)
    {
        byte[] buf = new byte[65536];
        using (var ms = new MemoryStream())
        {
            while (ws.State == WebSocketState.Open && !ct.IsCancellationRequested)
            {
                ms.SetLength(0);
                WebSocketReceiveResult res;
                do
                {
                    res = await ws.ReceiveAsync(new ArraySegment<byte>(buf), ct);
                    if (res.MessageType == WebSocketMessageType.Close) return;
                    ms.Write(buf, 0, res.Count);
                } while (!res.EndOfMessage);

                if (res.MessageType == WebSocketMessageType.Binary)
                {
                    ReceiveBinaryInput(ms.ToArray());
                    continue;
                }

                string txt = Encoding.UTF8.GetString(ms.ToArray());
                Dictionary<string, object> obj = null;
                try { obj = _json.Deserialize<Dictionary<string, object>>(txt); } catch { continue; }
                if (obj == null) continue;

                string mtype = GetStr(obj, "type", "");
                if (mtype == "video-ready")
                {
                    int cur = Interlocked.Decrement(ref _inFlight);
                    if (cur < 0) Interlocked.Exchange(ref _inFlight, 0);
                    _creditEvent.Set();
                }
                else if (mtype == "request-keyframe")
                {
                    _forceKeyframe = true;
                }
                else if (mtype == "start-stream")
                {
                    _activeDisplay = FindDisplay(GetStr(obj, "display_id", ""));
                    _fps = GetInt(obj, "fps", 24);
                    _maxW = GetInt(obj, "max_w", 1920);
                    _maxH = GetInt(obj, "max_h", 1080);
                    _quality = GetInt(obj, "quality", 72);
                    _showCursor = GetBool(obj, "show_cursor", true);
                    _viewOnly = GetBool(obj, "view_only", false);
                    _hasInputSeq = false;
                    Interlocked.Exchange(ref _inFlight, 0);
                    _forceKeyframe = true;
                    _streaming = true;
                    _creditEvent.Set();
                }
                else if (mtype == "stop-stream")
                {
                    _streaming = false;
                    ReleaseAll();
                }
                else if (mtype == "update-stream")
                {
                    _fps = GetInt(obj, "fps", _fps);
                    _maxW = GetInt(obj, "max_w", _maxW);
                    _maxH = GetInt(obj, "max_h", _maxH);
                    _quality = GetInt(obj, "quality", _quality);
                    _showCursor = GetBool(obj, "show_cursor", _showCursor);
                    bool nextVo = GetBool(obj, "view_only", _viewOnly);
                    if (nextVo && !_viewOnly) ReleaseAll();
                    _viewOnly = nextVo;
                    _forceKeyframe = true;
                }
                else if (mtype == "switch-display")
                {
                    ReleaseAll();
                    _activeDisplay = FindDisplay(GetStr(obj, "display_id", ""));
                    _forceKeyframe = true;
                    await SendJsonAsync(ws, new Dictionary<string, object>
                    {
                        { "type", "display-changed" },
                        { "display", _activeDisplay.ToDict() }
                    }, ct);
                }
                else if (mtype == "set-view-only")
                {
                    bool nextVo = GetBool(obj, "view_only", true);
                    if (nextVo && !_viewOnly) ReleaseAll();
                    _viewOnly = nextVo;
                }
                else if (mtype == "release-all")
                {
                    ReleaseAll();
                }
                else if (mtype == "text")
                {
                    TypeUnicode(GetStr(obj, "text", ""));
                }
                else if (mtype == "rpc")
                {
                    string rpcId = GetStr(obj, "id", "");
                    string action = GetStr(obj, "action", "");
                    await HandleRpcAsync(ws, rpcId, action, obj, ct);
                }
            }
        }
    }

    private async Task HandleRpcAsync(ClientWebSocket ws, string rpcId, string action, Dictionary<string, object> obj, CancellationToken ct)
    {
        Dictionary<string, object> data = new Dictionary<string, object>();
        string errMsg = null;
        try
        {
            if (action == "clipboard-get")
            {
                data["text"] = GetClipboardSta();
            }
            else if (action == "clipboard-set")
            {
                SetClipboardSta(GetStr(obj, "text", ""));
                data["ok"] = true;
            }
            else if (action == "file-drop")
            {
                data = SaveDroppedFile(
                    GetStr(obj, "filename", "drop.bin"),
                    GetStr(obj, "destination", "downloads"),
                    GetStr(obj, "data_b64", "")
                );
            }
            else
            {
                throw new InvalidOperationException("Unsupported RPC action: " + action);
            }
        }
        catch (Exception ex)
        {
            errMsg = ex.Message;
        }

        if (errMsg == null)
        {
            await SendJsonAsync(ws, new Dictionary<string, object>
            {
                { "type", "rpc-result" },
                { "id", rpcId },
                { "ok", true },
                { "data", data }
            }, ct);
        }
        else
        {
            await SendJsonAsync(ws, new Dictionary<string, object>
            {
                { "type", "rpc-result" },
                { "id", rpcId },
                { "ok", false },
                { "error", errMsg }
            }, ct);
        }
    }
}
'@

Add-Type -TypeDefinition $csharp -ReferencedAssemblies "System.Drawing", "System.Windows.Forms", "System.Web.Extensions"

$agent = New-Object VaultOSDeskHost
if ($Once) {
    Write-Output ($agent.RunSmokeOnce())
    exit 0
}

$agent.RunForever($VaultOSUrl)

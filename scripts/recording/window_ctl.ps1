# window_ctl.ps1 <title-substring> <front|min|max>: find top-level windows whose title contains the text.
param([string]$Match, [string]$Action)
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class WC {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr p);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, int f, int e);
  public static List<IntPtr> Find(string m) {
    var r = new List<IntPtr>();
    EnumWindows((h, p) => { var sb = new StringBuilder(512); GetWindowText(h, sb, 512);
      if (IsWindowVisible(h) && sb.ToString().IndexOf(m, StringComparison.OrdinalIgnoreCase) >= 0) r.Add(h); return true; }, IntPtr.Zero);
    return r;
  }
  public static string Title(IntPtr h) { var sb = new StringBuilder(512); GetWindowText(h, sb, 512); return sb.ToString(); }
}
"@
$hs = [WC]::Find($Match)
if ($hs.Count -eq 0) { "no window matching $Match"; exit 0 }
foreach ($h in $hs) {
  switch ($Action) {
    'min' { [WC]::ShowWindow($h, 6) | Out-Null }
    'max' { [WC]::ShowWindow($h, 9) | Out-Null; [WC]::ShowWindow($h, 3) | Out-Null
            [WC]::keybd_event(0x12,0,0,0); [WC]::keybd_event(0x12,0,2,0); [WC]::BringWindowToTop($h) | Out-Null; [WC]::SetForegroundWindow($h) | Out-Null }
  }
  "$Action -> $([WC]::Title($h))"
}

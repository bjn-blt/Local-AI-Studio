# Invoked only by a user's Choose Save Folder action in the local dashboard.
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
# FolderBrowserDialog uses a native shell window. Raising an invisible owner
# alone does not reliably raise that window when the web browser has focus.
# This thread-local scope raises only our actual dialog, once, then releases
# its temporary TopMost flag without activating it again.
Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

public sealed class LocalAIFolderForeground : IDisposable
{
    private delegate bool EnumWindowProc(IntPtr window, IntPtr parameter);
    private delegate void TimerProc(IntPtr window, uint message, UIntPtr id, uint time);
    [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll")] private static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong(IntPtr window, int index);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool EnumThreadWindows(uint thread, EnumWindowProc callback, IntPtr parameter);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern UIntPtr SetTimer(IntPtr window, UIntPtr id, uint interval, TimerProc callback);
    [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static extern bool KillTimer(IntPtr window, UIntPtr id);

    private readonly IntPtr owner;
    private readonly uint process;
    private readonly uint thread;
    private readonly EnumWindowProc enumerate;
    private readonly TimerProc callback;
    private readonly Stopwatch elapsed = Stopwatch.StartNew();
    private UIntPtr timer;
    private IntPtr dialog;
    private long raisedAt;
    private bool releaseTopmost;
    private bool disposed;

    public LocalAIFolderForeground(IntPtr ownerWindow)
    {
        process = GetCurrentProcessId();
        thread = GetCurrentThreadId();
        uint ownerProcess;
        if (ownerWindow == IntPtr.Zero || GetWindowThreadProcessId(ownerWindow, out ownerProcess) != thread || ownerProcess != process)
            throw new ArgumentException("The folder-dialog owner must belong to this process and thread.");
        owner = ownerWindow;
        enumerate = FindDialog;
        callback = Tick;
        timer = SetTimer(IntPtr.Zero, UIntPtr.Zero, 50, callback);
        if (timer == UIntPtr.Zero)
            throw new InvalidOperationException("Could not prepare the folder dialog.");
    }

    private bool IsOurDialog(IntPtr window)
    {
        uint windowProcess;
        if (window == IntPtr.Zero || GetWindowThreadProcessId(window, out windowProcess) != thread || windowProcess != process || GetAncestor(window, 3) != owner)
            return false;
        var name = new StringBuilder(64);
        return GetClassName(window, name, name.Capacity) > 0 && name.ToString() == "#32770";
    }

    private bool FindDialog(IntPtr window, IntPtr parameter)
    {
        if (!IsOurDialog(window) || !IsWindowVisible(window))
            return true;
        dialog = window;
        raisedAt = elapsed.ElapsedMilliseconds;
        releaseTopmost = (GetWindowLong(window, -20) & 0x00000008) == 0;
        // No position/size changes, and no browser or unrelated window handles.
        SetWindowPos(window, new IntPtr(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040 | 0x0200);
        SetForegroundWindow(window); // Windows may decline keyboard activation.
        return false;
    }

    private void Tick(IntPtr window, uint message, UIntPtr id, uint time)
    {
        if (disposed) return;
        // Never let a managed exception escape a native modal-loop callback.
        try
        {
            if (dialog != IntPtr.Zero)
            {
                if (elapsed.ElapsedMilliseconds - raisedAt >= 300)
                    Dispose();
            }
            else if (elapsed.ElapsedMilliseconds >= 20000)
                Dispose();
            else
                EnumThreadWindows(thread, enumerate, IntPtr.Zero);
        }
        catch { Dispose(); }
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        if (timer != UIntPtr.Zero)
        {
            KillTimer(IntPtr.Zero, timer);
            timer = UIntPtr.Zero;
        }
        if (releaseTopmost && IsOurDialog(dialog))
            SetWindowPos(dialog, new IntPtr(-2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200);
        elapsed.Stop();
        GC.KeepAlive(callback);
        GC.KeepAlive(enumerate);
    }
}
'@
[Windows.Forms.Application]::EnableVisualStyles()
$dialog=[Windows.Forms.FolderBrowserDialog]::new()
$owner=[Windows.Forms.Form]::new()
$foreground=$null
try {
    # Create a hidden owner handle without showing or activating another form.
    $owner.ShowInTaskbar=$false
    $owner.Width=1
    $owner.Height=1
    $owner.StartPosition=[Windows.Forms.FormStartPosition]::CenterScreen
    $foreground=[LocalAIFolderForeground]::new($owner.Handle)
    $dialog.Description='Choose where to save task inputs and results'
    $dialog.UseDescriptionForTitle=$true
    $dialog.ShowNewFolderButton=$true
    $dialog.SelectedPath=[Environment]::GetFolderPath('MyDocuments')
    if($dialog.ShowDialog($owner) -eq [Windows.Forms.DialogResult]::OK) {
        @{folder=$dialog.SelectedPath}|ConvertTo-Json -Compress
    } else { @{cancelled=$true}|ConvertTo-Json -Compress }
} finally {
    if($null -ne $foreground) { $foreground.Dispose() }
    $dialog.Dispose()
    $owner.Dispose()
}

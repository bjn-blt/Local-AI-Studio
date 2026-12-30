"""User-invoked native folder selection, without a filesystem-path API."""
import json
import os
from pathlib import Path
import shutil
import subprocess

from platform_runtime import ROOT,system_name


def choose_folder(root=ROOT):
    root=Path(root);system=system_name()
    if system=='windows':
        portable=root/'apps/powershell/pwsh.exe'
        shell=portable if portable.is_file() else Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
        command=[str(shell),'-NoProfile','-NonInteractive','-STA','-File',str(root/'scripts/launch/choose-storage.ps1')]
    elif system=='macos':
        command=['/usr/bin/osascript','-e','activate','-e','POSIX path of (choose folder with prompt "Choose where to save this task’s files")']
    elif system=='linux':
        if shutil.which('zenity'):command=['zenity','--file-selection','--directory','--title=Choose save folder']
        elif shutil.which('kdialog'):command=['kdialog','--getexistingdirectory',str(Path.home()),'--title','Choose save folder']
        else:raise RuntimeError('A native folder dialog needs Zenity (GNOME) or KDialog (KDE). The default output folder remains available.')
    else:raise RuntimeError('This operating system is not supported')
    try:
        result=subprocess.run(command,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=180,
            **({'creationflags':getattr(subprocess,'CREATE_NO_WINDOW',0)} if system=='windows' else {}))
    except subprocess.TimeoutExpired:raise ValueError('Folder selection timed out. Please try again.') from None
    if result.returncode:
        if system=='linux' and result.returncode==1 or system=='macos' and '-128' in result.stderr:return None
        raise RuntimeError('The native folder dialog could not open. Your draft and default output folder are retained.')
    if system=='windows':return json.loads(result.stdout).get('folder')
    selected=result.stdout.removesuffix('\n').removesuffix('\r')
    return selected or None

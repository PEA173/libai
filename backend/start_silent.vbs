' 梨最好食小说创作软件 - VBS 静默启动桥接器
' 通过 Windows Script Host 静默托管 start.bat，消除 CMD 黑窗闪烁
' 注意：必须用绝对路径启动。开机自启时工作目录是 System32，
' 且裸写 start.bat 会被 cmd 当成内置 start 命令 + ".bat" 参数，
' 导致每次开机弹出「Windows 找不到文件 '.bat'」。
Option Explicit

Dim fso, sh, scriptDir, batPath, cmdLine
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
batPath = fso.BuildPath(scriptDir, "start.bat")

' cmd /c ""<bat 绝对路径>"" —— 双引号包裹兼容路径含空格
cmdLine = "cmd.exe /c " & Chr(34) & Chr(34) & batPath & Chr(34) & Chr(34)

sh.CurrentDirectory = scriptDir
sh.Run cmdLine, 0, False

import { execFile } from "node:child_process";
import * as path from "node:path";
import { promisify } from "node:util";
import * as vscode from "vscode";
const execute = promisify(execFile);

/** Instead of a program: the shield this Windows shows for administrator rights. */
export const ADMINISTRATOR_SHIELD = "shield:";
/** Windows keeps the shield as a stock icon (number 77) of a library that differs by version, so ask where it is. */
const READ_SHIELD =
  "Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition 'using System;using System.Runtime.InteropServices;public class WtkShield{" +
  "[StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]public struct Info{public int size;public IntPtr icon;public int system;public int index;[MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)]public string path;}" +
  "[DllImport(\"shell32.dll\",CharSet=CharSet.Unicode)]public static extern int SHGetStockIconInfo(int id,uint flags,ref Info info);" +
  "[DllImport(\"user32.dll\",CharSet=CharSet.Unicode)]public static extern uint PrivateExtractIcons(string file,int index,int width,int height,IntPtr[] icons,uint[] ids,uint count,uint flags);}'; " +
  "$info=New-Object WtkShield+Info; $info.size=[Runtime.InteropServices.Marshal]::SizeOf($info); $icons=New-Object IntPtr[] 1; $ids=New-Object uint32[] 1; " +
  "if ([WtkShield]::SHGetStockIconInfo(77,0,[ref]$info) -eq 0 -and [WtkShield]::PrivateExtractIcons($info.path,$info.index,64,64,$icons,$ids,1,0) -eq 1) { $icon=[Drawing.Icon]::FromHandle($icons[0]) }; ";

export async function executableIcon(
  file: string,
): Promise<vscode.Uri | undefined> {
  if (process.platform !== "win32") return;
  // For a path with forward slashes, Windows gives the icon of a blank page.
  const encoded = Buffer.from(path.isAbsolute(file) ? path.normalize(file) : file, "utf8").toString("base64");
  const read = file === ADMINISTRATOR_SHIELD ? READ_SHIELD :
    "$file=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" +
    encoded +
    "')); " +
    "if (![IO.Path]::IsPathRooted($file)) { $name=[IO.Path]::GetFileNameWithoutExtension($file); $processes=[Diagnostics.Process]::GetProcessesByName($name); try { if ($processes.Length) { $file=$processes[0].MainModule.FileName } } finally { foreach ($entry in $processes) { $entry.Dispose() } } }; " +
    "if ([IO.Path]::IsPathRooted($file)) { $icon=[Drawing.Icon]::ExtractAssociatedIcon($file) }; ";
  const script =
    "Add-Type -AssemblyName System.Drawing; $icon=$null; $bitmap=$null; $stream=$null; try { " +
    read +
    "if ($icon) { $bitmap=$icon.ToBitmap(); $stream=[IO.MemoryStream]::new(); $bitmap.Save($stream,[Drawing.Imaging.ImageFormat]::Png); [Convert]::ToBase64String($stream.ToArray()) } " +
    "} finally { if ($stream) {$stream.Dispose()}; if ($bitmap) {$bitmap.Dispose()}; if ($icon) {$icon.Dispose()} }";
  try {
    const { stdout } = await execute(
      path.join(
        process.env.SystemRoot || "C:\\Windows",
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
      ),
      [
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        Buffer.from(script, "utf16le").toString("base64"),
      ],
      { windowsHide: true, timeout: 8000, maxBuffer: 262144 },
    );
    const png = stdout.trim();
    if (/^[A-Za-z0-9+/]+={0,2}$/.test(png))
      return vscode.Uri.parse("data:image/png;base64," + png);
  } catch {
    return;
  }
}

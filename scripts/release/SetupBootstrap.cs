// Small Windows/.NET Framework bootstrap; no network, policy or registry changes.
// The full installer and every bundled PowerShell file are verified before launch.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

internal static class SetupBootstrap {
    private static string ReadText(ZipArchiveEntry entry, long limit) {
        if (entry == null || entry.Length > limit) throw new InvalidDataException("Missing/oversized package metadata.");
        using (Stream stream = entry.Open())
        using (StreamReader reader = new StreamReader(stream, new UTF8Encoding(false, true))) return reader.ReadToEnd();
    }
    private static void SafeName(string name) {
        if (String.IsNullOrEmpty(name) || name[0] == '/' || name.IndexOfAny(new char[] {'\\', ':', '<', '>', '"', '|', '?', '*'}) >= 0)
            throw new InvalidDataException("Unsafe archive path.");
        foreach (string part in name.Split('/')) {
            string stem = part.Split('.')[0].ToUpperInvariant();
            if (part.Length == 0 || part == "." || part == ".." || part.EndsWith(".") || part.EndsWith(" ") || part.Any(c => c < 32) ||
                new string[] {"CON", "PRN", "AUX", "NUL"}.Contains(stem) ||
                ((stem.StartsWith("COM") || stem.StartsWith("LPT")) && stem.Length == 4 && stem[3] >= '1' && stem[3] <= '9'))
                throw new InvalidDataException("Unsafe Windows archive path.");
        }
    }
    private static string HashFile(string path) {
        using (SHA256 hash = SHA256.Create())
        using (Stream stream = File.OpenRead(path)) return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }
    private static void ExtractVerified(ZipArchiveEntry entry, string target, string expectedHash, List<string> created) {
        Directory.CreateDirectory(Path.GetDirectoryName(target));
        using (Stream source = entry.Open())
        using (Stream destination = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None)) source.CopyTo(destination);
        created.Add(target);
        if (HashFile(target) != expectedHash) throw new InvalidDataException("Bootstrap component hash mismatch: " + entry.FullName);
    }
    private static string Quote(string value) {
        if (value.Contains("\"") || value.Contains("\r") || value.Contains("\n")) throw new ArgumentException("Unsupported path characters.");
        return "\"" + value + "\"";
    }
    private static void Cleanup(string directory, List<string> files) {
        if (directory == null) return;
        string parent = Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar);
        if (!String.Equals(Path.GetDirectoryName(directory), parent, StringComparison.OrdinalIgnoreCase) ||
            !Path.GetFileName(directory).StartsWith("LocalAIStudioSetup-", StringComparison.Ordinal)) return;
        try {
            foreach (string file in files) {
                if (File.Exists(file) && (File.GetAttributes(file) & FileAttributes.ReparsePoint) == 0) File.Delete(file);
            }
            // Remove empty known descendants only; never recursively remove unknown files/links.
            foreach (string path in files.Select(Path.GetDirectoryName).Distinct().OrderByDescending(s => s.Length)) {
                string current = path;
                while (current != null && current.StartsWith(directory, StringComparison.OrdinalIgnoreCase)) {
                    if (Directory.Exists(current) && (File.GetAttributes(current) & FileAttributes.ReparsePoint) == 0 && !Directory.EnumerateFileSystemEntries(current).Any()) Directory.Delete(current);
                    if (current == directory) break;
                    current = Path.GetDirectoryName(current);
                }
            }
            if (Directory.Exists(directory) && !Directory.EnumerateFileSystemEntries(directory).Any()) Directory.Delete(directory);
        } catch { Console.WriteLine("Temporary installer files were retained at: " + directory); }
    }
    public static int Main(string[] args) {
        string temporary = null;
        List<string> created = new List<string>();
        try {
            if (args.Length > 0 && args[0] == "--help") {
                Console.WriteLine("Local AI Studio Setup [offline-package.zip]\nUse --inspect package.zip for a read-only manifest check.\nInstalls to a NEW C:\\AI after explicit license acceptance. No network or Windows policy changes.");
                return 0;
            }
            bool inspect = args.Length > 0 && args[0] == "--inspect";
            string executableFolder = AppDomain.CurrentDomain.BaseDirectory;
            string package = Path.GetFullPath(inspect ? args[1] : args.Length > 0 ? args[0] : Path.Combine(executableFolder, "Local-AI-Studio-offline.zip"));
            if (!inspect && (Directory.Exists(@"C:\AI") || File.Exists(@"C:\AI"))) throw new IOException("C:\\AI already exists. Nothing was changed. This installer does not merge or overwrite workspaces.");
            if (!Environment.Is64BitOperatingSystem) throw new PlatformNotSupportedException("64-bit Windows is required.");
            using (ZipArchive archive = ZipFile.OpenRead(package)) {
                JavaScriptSerializer serializer = new JavaScriptSerializer {MaxJsonLength = 67108864, RecursionLimit = 100};
                Dictionary<string, object> manifest = serializer.Deserialize<Dictionary<string, object>>(ReadText(archive.GetEntry("package-manifest.json"), 67108864));
                if (Convert.ToInt32(manifest["schema"]) != 1 || (!inspect && (string)manifest["profile"] != "personal-offline") || (string)manifest["install_prefix"] != @"C:\AI")
                    throw new InvalidDataException("Use the complete personal-offline package with this bootstrap.");
                Dictionary<string, Dictionary<string, object>> expected = new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);
                foreach (object value in (IEnumerable)manifest["entries"]) {
                    Dictionary<string, object> entry = (Dictionary<string, object>)value;
                    string name = (string)entry["path"]; SafeName(name); expected.Add(name, entry);
                }
                Dictionary<string, ZipArchiveEntry> entries = new Dictionary<string, ZipArchiveEntry>(StringComparer.OrdinalIgnoreCase);
                foreach (ZipArchiveEntry entry in archive.Entries) {
                    SafeName(entry.FullName); entries.Add(entry.FullName, entry);
                    if (entry.FullName == "package-manifest.json") continue;
                    if (!expected.ContainsKey(entry.FullName) || entry.Length != Convert.ToInt64(expected[entry.FullName]["bytes"]) ||
                        entry.FullName != (string)expected[entry.FullName]["path"] || ((entry.ExternalAttributes >> 16) & 0xf000) == 0xa000)
                        throw new InvalidDataException("Archive entries differ from the manifest.");
                }
                if (entries.Count != expected.Count + 1) throw new InvalidDataException("Incomplete package.");
                if (inspect) {
                    Console.WriteLine("Manifest inspected: " + manifest["profile"] + ", " + expected.Count + " payload files, " + manifest["logical_bytes"] + " bytes. No files extracted or executed; payload hashes not streamed in this inspection.");
                    return 0;
                }
                Console.WriteLine(ReadText(archive.GetEntry("docs/release-notices.md"), 1048576));
                Console.WriteLine("Type ACCEPT after reviewing the included terms, or press Enter to cancel:");
                if (Console.ReadLine() != "ACCEPT") { Console.WriteLine("Cancelled. No destination files created."); return 2; }
                long total = Convert.ToInt64(manifest["logical_bytes"]);
                long reserve = 75L * 1024 * 1024 * 1024;
                DriveInfo installDrive = new DriveInfo(@"C:\");
                if (installDrive.AvailableFreeSpace < total + reserve + 512L * 1024 * 1024) throw new IOException("Insufficient disk space beyond the 75 GiB reserve.");
                string tempRoot = Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar);
                temporary = Path.Combine(tempRoot, "LocalAIStudioSetup-" + Guid.NewGuid().ToString("N"));
                if (Directory.Exists(temporary)) throw new IOException("Temporary folder unexpectedly exists.");
                Directory.CreateDirectory(temporary);
                string installerName = "scripts/release/install_package.ps1";
                string powerShellName = "apps/powershell/pwsh.exe";
                if (!expected.ContainsKey(installerName) || !expected.ContainsKey(powerShellName)) throw new InvalidDataException("The packaged installer/PowerShell is missing.");
                Console.WriteLine("Verifying the bundled installer runtime...");
                foreach (KeyValuePair<string, Dictionary<string, object>> entry in expected) {
                    if (!entry.Key.StartsWith("apps/powershell/", StringComparison.Ordinal) && entry.Key != installerName) continue;
                    string target = Path.GetFullPath(Path.Combine(temporary, entry.Key.Replace('/', Path.DirectorySeparatorChar)));
                    if (!target.StartsWith(temporary + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Bootstrap path escaped its folder.");
                    ExtractVerified(entries[entry.Key], target, (string)entry.Value["sha256"], created);
                }
                ProcessStartInfo start = new ProcessStartInfo(Path.Combine(temporary, powerShellName.Replace('/', Path.DirectorySeparatorChar)));
                start.UseShellExecute = false; start.CreateNoWindow = true;
                start.Arguments = "-NoProfile -NonInteractive -File " + Quote(Path.Combine(temporary, installerName.Replace('/', Path.DirectorySeparatorChar))) + " -PackagePath " + Quote(package) + " -AcceptLicenses";
                Console.WriteLine("Verifying and installing all package files. Existing workspaces will never be overwritten.");
                using (Process child = Process.Start(start)) {
                    child.WaitForExit();
                    if (child.ExitCode != 0) throw new IOException("The installer did not complete. Read its message above.");
                }
                Console.WriteLine("Installed and verified. Double-click C:\\AI\\Start Local AI Studio.cmd when ready.");
            }
            return 0;
        } catch (Exception error) { Console.Error.WriteLine("Setup stopped: " + error.Message); return 1; }
        finally { Cleanup(temporary, created); }
    }
}

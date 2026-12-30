// Windows native preview bootstrap. No PowerShell or administrator elevation.
// Build on Windows with the .NET Framework C# compiler; see release/build_native.py.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;

internal static class NativeSetup {
    const string Version = "0.13.3";
    const string Archive = "uv-x86_64-pc-windows-msvc.zip";
    const string Sha256 = "bb701bd35b586c45966654ea2703c9bd116a6a4fc0a8ca755bd644c2c41c5ebe";
    static string Hash(string path) {
        using (var stream = File.OpenRead(path)) using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }
    static string Quote(string value) {
        var result = new StringBuilder("\""); int slashes = 0;
        foreach (char c in value) {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { result.Append('\\', slashes * 2 + 1); result.Append(c); slashes = 0; continue; }
            result.Append('\\', slashes); slashes = 0; result.Append(c);
        }
        result.Append('\\', slashes * 2); return result.Append('"').ToString();
    }
    static int Run(string executable, string[] arguments, string source, string bootstrapHome) {
        var start = new ProcessStartInfo(executable, String.Join(" ", arguments.Select(Quote)));
        start.UseShellExecute = false; start.WorkingDirectory = source;
        start.EnvironmentVariables["UV_NO_CONFIG"] = "1";
        start.EnvironmentVariables["UV_PYTHON_INSTALL_BIN"] = "0";
        start.EnvironmentVariables["UV_PYTHON_INSTALL_DIR"] = Path.Combine(bootstrapHome, "python");
        start.EnvironmentVariables["UV_CACHE_DIR"] = Path.Combine(bootstrapHome, "cache");
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        using (var child = Process.Start(start)) { child.WaitForExit(); return child.ExitCode; }
    }
    static int Main(string[] args) {
        string work = null;
        try {
            if (args.Contains("--help") || args.Contains("-h")) {
                Console.WriteLine("Local AI Studio native setup (Windows x64)");
                Console.WriteLine("Setup.exe [--accept] [--home FOLDER] [--resume]");
                Console.WriteLine("Extract the complete native release first. No administrator access required.");
                return 0;
            }
            if (!Environment.Is64BitOperatingSystem || Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE") == "ARM64")
                throw new InvalidOperationException("This preview requires Windows x64.");
            string source = Path.GetDirectoryName(System.Reflection.Assembly.GetExecutingAssembly().Location);
            string script = Path.Combine(source, "scripts", "native", "bootstrap.py");
            if (!File.Exists(script)) throw new InvalidOperationException("Extract the complete release first; do not run Setup from inside the ZIP.");
            bool accept = args.Contains("--accept");
            if (!accept) {
                Console.WriteLine("Local AI Studio native preview");
                Console.WriteLine("Installs privately under your local application-data folder.");
                Console.WriteLine("Downloads pinned Python 3.12.15 and core dependencies. Model packs are separate.");
                Console.WriteLine("No administrator, global Python/PATH change or automatic startup.");
                Console.WriteLine("Read docs/native-installation.md, then type INSTALL to continue:");
                if (Console.ReadLine() != "INSTALL") return 0;
            }
            work = Path.Combine(Path.GetTempPath(), "local-ai-studio-bootstrap-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(work);
            string archive = Path.Combine(work, Archive);
            string bundled = Path.Combine(source, "native-tools", Archive);
            if (File.Exists(bundled)) File.Copy(bundled, archive, false);
            else {
                Console.WriteLine("Downloading uv " + Version + " (15.2 MB); SHA-256 verification follows.");
                ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
                using (var client = new WebClient()) client.DownloadFile("https://github.com/astral-sh/uv/releases/download/"+Version+"/"+Archive, archive);
            }
            if (Hash(archive) != Sha256) throw new InvalidOperationException("uv archive SHA-256 mismatch. Nothing was installed.");
            string uv = Path.Combine(work, "uv.exe");
            using (var zip = ZipFile.OpenRead(archive)) {
                var matches = zip.Entries.Where(e => e.FullName == "uv.exe").ToArray();
                if (matches.Length != 1 || matches[0].Length > 100 * 1024 * 1024) throw new InvalidOperationException("Unexpected uv archive layout.");
                using (var input = matches[0].Open()) using (var output = new FileStream(uv, FileMode.CreateNew)) input.CopyTo(output);
            }
            string bootstrapHome = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Local AI Studio Bootstrap");
            var arguments = new System.Collections.Generic.List<string> { "run", "--no-config", "--no-project", "--python", "3.12.15", script, "install", "--source", source, "--uv", uv, "--accept" };
            if (!File.Exists(Path.Combine(source, "package-manifest.json"))) arguments.Add("--source-checkout");
            foreach (string arg in args.Where(a => a != "--accept")) arguments.Add(arg);
            int code = Run(uv, arguments.ToArray(), source, bootstrapHome);
            Console.WriteLine(code == 0 ? "Installation complete. Use Start Local AI Studio in the installed folder." : "Installation did not complete. Read the error above; matching incomplete installs support --resume.");
            if (!accept) { Console.WriteLine("Press Enter to close."); Console.ReadLine(); }
            return code;
        } catch (Exception error) {
            Console.Error.WriteLine("Installation stopped: " + error.Message);
            if (!args.Contains("--accept")) { Console.WriteLine("Press Enter to close."); Console.ReadLine(); }
            return 1;
        } finally {
            if (work != null) {
                // Exact random directory created above, containing only our two known files.
                foreach (string name in new[] { Archive, "uv.exe" }) {
                    string path = Path.Combine(work, name); if (File.Exists(path)) File.Delete(path);
                }
                if (Directory.Exists(work) && !Directory.EnumerateFileSystemEntries(work).Any()) Directory.Delete(work);
            }
        }
    }
}

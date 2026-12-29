using System;
using System.Text;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
class SilverEntry {
    static string Quote(string s) {
        var b=new StringBuilder("\""); int n=0;
        foreach(char c in s) {
            if(c=='\\'){n++; continue;}
            if(c=='"') b.Append('\\',2*n+1);
            else b.Append('\\',n);
            b.Append(c); n=0;
        }
        return b.Append('\\',2*n).Append('"').ToString();
    }
    [STAThread] static int Main(string[] args) {
        string dir=AppDomain.CurrentDomain.BaseDirectory;
#if CLI
        const string exe=@"runtime\python.exe", script="api_cli.py";
#else
        const string exe=@"runtime\pythonw.exe", script="explorer_app.pyw";
#endif
        try {
            if(!File.Exists(Path.Combine(dir,script)) || !File.Exists(Path.Combine(dir,exe)))throw new IOException("请完整解压助手目录。");
            var cmd=new StringBuilder("-X utf8 -B -E -s ").Append(Quote(Path.Combine(dir,script)));
#if CLI
            foreach(string s in args) cmd.Append(" ").Append(Quote(s));
#endif
            using(var child=Process.Start(new ProcessStartInfo{
                FileName=Path.Combine(dir,exe), WorkingDirectory=dir,
                UseShellExecute=false,Arguments=cmd.ToString()
            })) {
#if CLI
                child.WaitForExit(); return child.ExitCode;
#else
                return 0;
#endif
            }
        } catch(Exception e){
#if CLI
            Console.Error.WriteLine(e.Message);
#else
            MessageBox.Show(e.Message,"白银之城助手");
#endif
            return 1;
        }
    }
}

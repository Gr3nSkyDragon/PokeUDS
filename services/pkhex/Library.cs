using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

// The helper as a native library, for a platform that starts no second process (the iOS app, examples/ios): the same
// request loop (Program.Serve), reading requests from one pipe and writing replies to another; pokeuds/pkhex.py's
// _Library runs it on a thread. After pokeldn's services/pkhex/Library.cs (AGPL-3.0).
static class Library
{
    [UnmanagedCallersOnly(EntryPoint = "pokeuds_pkhex_serve")]
    static void Serve(int requests, int replies)
    {
        var input = new FileStream(new SafeFileHandle(requests, ownsHandle: true), FileAccess.Read);
        var output = new FileStream(new SafeFileHandle(replies, ownsHandle: true), FileAccess.Write);
        Console.SetIn(new StreamReader(input));
        Console.SetOut(new StreamWriter(output) { AutoFlush = true });
        Program.Serve();
        Console.Out.Flush();
        output.Dispose();
    }
}

using System.Runtime.InteropServices;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;

// The helper as a native library, for a platform that starts no second process (the iOS app, examples/ios): the same
// request loop (Program.Serve), reading requests from one pipe and writing replies to another; pokeuds/pkhex.py's
// _Library runs it on a thread. After pokeldn's services/pkhex/Library.cs (AGPL-3.0).
//
// NativeAOT installs its crash handlers the first time managed code runs. examples/ios/src/main.m calls Init on the
// main thread before Python starts, and starts Python with signal handlers off, so those handlers stay the runtime's.
// An exception that leaves Serve FailFasts the whole app; it is answered on the reply pipe instead, and Python reports
// that PKHeX stopped.
static class Library
{
    [UnmanagedCallersOnly(EntryPoint = "pokeuds_pkhex_init")]
    static void Init()
    {
    }

    [UnmanagedCallersOnly(EntryPoint = "pokeuds_pkhex_serve")]
    static void Serve(int requests, int replies)
    {
        StreamWriter? output = null;
        try
        {
            var input = new FileStream(new SafeFileHandle(requests, ownsHandle: true), FileAccess.Read);
            var raw = new FileStream(new SafeFileHandle(replies, ownsHandle: true), FileAccess.Write);
            output = new StreamWriter(raw) { AutoFlush = true };
            Console.SetIn(new StreamReader(input));
            Console.SetOut(output);
            Program.Serve();
            output.Flush();
        }
        catch (Exception e)
        {
            try
            {
                output?.WriteLine("{\"ok\":false,\"error\":" + JsonSerializer.Serialize(e.Message) + "}");
                output?.Flush();
            }
            catch
            {
                // The pipe was never opened, or it is already closed: disposing it below ends Python's read.
            }
        }
        finally
        {
            try { output?.Dispose(); } catch { }
        }
    }
}

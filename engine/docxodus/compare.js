// compare.js --- the comparison behind "Show my edits as tracked changes" (send.py), in a worker so the page stays usable.
// In: {old, now: ArrayBuffer (.docx), author, date}. Out: {ok, bytes} or {ok: false, error}.
// _framework/ is Docxodus's WebAssembly build (see README.md here); nothing leaves this computer.
let ready = null;
async function start() {
  const { dotnet } = await import('./_framework/dotnet.js');
  const rt = await dotnet.withDiagnosticTracing(false).create();
  return (await rt.getAssemblyExports(rt.getConfig().mainAssemblyName)).DocxodusWasm.DocxDiffBridge;
}
// addEventListener, not self.onmessage: with that set, .NET takes this worker for one of its own threads and never starts
self.addEventListener('message', async (ev) => {
  const m = ev.data;
  try {
    ready = ready || start();
    const bridge = await ready;
    const out = bridge.Compare(new Uint8Array(m.old), new Uint8Array(m.now), JSON.stringify({
      authorForRevisions: m.author, dateTimeForRevisions: m.date, preAcceptInputRevisions: true }));
    if (!out.length) throw new Error('the comparison gave nothing back');
    const bytes = out.slice().buffer;
    self.postMessage({ ok: true, bytes }, [bytes]);
  } catch (e) {
    ready = null;
    self.postMessage({ ok: false, error: String((e && e.message) || e) });
  }
});

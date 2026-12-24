// main.swift --- the native shell of Suntagma.
//
// A small AppKit program (no Xcode project needed: build_app.sh compiles it with `swiftc`). It does what the shell launcher
// did, and a little more:
//   * starts the Python server inside the app (Resources/app/launch.sh) or reuses one already running
//   * shows the editor in its own window (WKWebView, the web engine of Safari) with one Dock icon
//   * File > Open Folder... (and dropping a folder on the Dock icon) opens another volume or paper
//   * handles JavaScript alerts/confirms, file pickers (Import) and downloads (Export), which a bare web view does not
//   * quits the server when the window closes
// Build:  swiftc -O main.swift -framework Cocoa -framework WebKit -o Suntagma

import Cocoa
import WebKit

final class Box { var value = false }

func jsQuote(_ s: String) -> String {
    guard let d = try? JSONSerialization.data(withJSONObject: [s], options: []), var t = String(data: d, encoding: .utf8) else { return "''" }
    t.removeFirst(); t.removeLast()
    return t
}

func ping(_ port: Int) -> Bool {
    guard let url = URL(string: "http://127.0.0.1:\(port)/api/ping") else { return false }
    let ok = Box()
    let sem = DispatchSemaphore(value: 0)
    var req = URLRequest(url: url)
    req.timeoutInterval = 1.5
    URLSession.shared.dataTask(with: req) { data, _, _ in
        if let d = data, let s = String(data: d, encoding: .utf8), s.contains("suntagma") || s.contains("volume-editor") { ok.value = true }
        sem.signal()
    }.resume()
    _ = sem.wait(timeout: .now() + 2.5)
    return ok.value
}

func portInUse(_ port: Int) -> Bool {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    if fd < 0 { return false }
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = UInt16(port).bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    let r = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
    }
    return r == 0
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let firstPort = 8765
    var port = 8765
    var window: NSWindow!
    var web: WKWebView!
    var child: Process?
    var ready = false
    var quitting = false
    var pendingFolder: String?
    var afterFirstLoad: String?
    var titleObs: NSKeyValueObservation?
    var downloads: [ObjectIdentifier: URL] = [:]

    var base: String { "http://127.0.0.1:\(port)" }

    // MARK: launch
    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        titleObs = web.observe(\.title, options: [.new]) { [weak self] w, _ in
            DispatchQueue.main.async { self?.window.title = (w.title?.isEmpty == false ? w.title! : "Suntagma") }
        }
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Suntagma"
        window.contentView = web
        window.setFrameAutosaveName("SuntagmaMain")
        if !window.setFrameUsingName("SuntagmaMain") { window.center() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web.loadHTMLString("<body style='font:16px -apple-system;color:#5B636B;display:flex;height:100vh;align-items:center;justify-content:center'><div>Starting Suntagma…</div></body>", baseURL: nil)

        DispatchQueue.global().async { [weak self] in
            guard let self = self else { return }
            if ping(self.firstPort) {
                self.port = self.firstPort                                  // a copy is already running: use it
            } else if !self.startServer() {
                return
            }
            var waited = 0.0
            while waited < 90 {
                if ping(self.port) { break }
                if let c = self.child, !c.isRunning { break }
                Thread.sleep(forTimeInterval: 0.3); waited += 0.3
            }
            DispatchQueue.main.async {
                if ping(self.port) {
                    self.ready = true
                    self.afterFirstLoad = self.pendingFolder
                    self.pendingFolder = nil
                    self.web.load(URLRequest(url: URL(string: self.base + "/workspace")!))
                } else {
                    self.fail("The editor did not start. The log at ~/Library/Logs/Suntagma.log says why (Help > Show log).")
                }
            }
        }
    }

    @discardableResult
    func startServer() -> Bool {
        var p = firstPort
        while portInUse(p) && p < firstPort + 40 { p += 1 }
        port = p
        let res = Bundle.main.resourcePath ?? ""
        let launch = res + "/app/launch.sh"
        guard FileManager.default.fileExists(atPath: launch) else {
            DispatchQueue.main.async { self.fail("This copy of the app is incomplete: \(launch) is missing.") }
            return false
        }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [launch, "--no-browser", "--port", String(port)]
        var env = ProcessInfo.processInfo.environment
        env["VOLUME_BUNDLED"] = "1"
        env["VOLUME_NATIVE"] = "1"
        env["VOLUME_PYTHON"] = res + "/python/bin/python3"
        env["PATH"] = res + "/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        proc.environment = env
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        proc.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, !self.quitting else { return }
                if self.ready { NSApp.terminate(nil) }                      // the Quit button inside the editor stops the server
            }
        }
        do { try proc.run() } catch {
            DispatchQueue.main.async { self.fail("Could not start the editor: \(error.localizedDescription)") }
            return false
        }
        child = proc
        return true
    }

    func fail(_ msg: String) {
        let a = NSAlert()
        a.messageText = "Suntagma"
        a.informativeText = msg
        a.addButton(withTitle: "Show log")
        a.addButton(withTitle: "Quit")
        if a.runModal() == .alertFirstButtonReturn { showLog() }
        quitting = true
        NSApp.terminate(nil)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        if let c = child, c.isRunning { c.terminate() }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    // A folder dropped on the Dock icon, or "Open With" in Finder.
    func application(_ app: NSApplication, open urls: [URL]) {
        for u in urls {
            var isDir: ObjCBool = false
            if FileManager.default.fileExists(atPath: u.path, isDirectory: &isDir), isDir.boolValue { openFolder(u.path); return }
        }
    }

    // MARK: opening a folder
    func openFolder(_ path: String) {
        if !ready { pendingFolder = path; return }
        let js = "(function(){if(typeof TOKEN==='undefined'){return}var f=document.createElement('form');f.method='post';f.action='/volumes/open';" +
                 "[['token',TOKEN],['folder'," + jsQuote(path) + "]].forEach(function(x){var i=document.createElement('input');i.type='hidden';i.name=x[0];i.value=x[1];f.appendChild(i)});" +
                 "document.body.appendChild(f);f.submit()})()"
        web.evaluateJavaScript(js, completionHandler: nil)
    }

    @objc func chooseFolder(_ sender: Any?) {
        let p = NSOpenPanel()
        p.canChooseDirectories = true
        p.canChooseFiles = false
        p.allowsMultipleSelection = false
        p.prompt = "Open"
        p.message = "Choose the folder of a volume or paper"
        if p.runModal() == .OK, let u = p.url { openFolder(u.path) }
    }

    @objc func showVolumes(_ sender: Any?) { web.evaluateJavaScript("if(typeof go==='function')go('/volumes')", completionHandler: nil) }
    @objc func goBack(_ sender: Any?) { web.evaluateJavaScript("var b=document.querySelector('#bk');if(b)b.click()", completionHandler: nil) }
    @objc func goForward(_ sender: Any?) { web.evaluateJavaScript("var b=document.querySelector('#fw');if(b)b.click()", completionHandler: nil) }
    @objc func reloadPage(_ sender: Any?) { web.reload() }
    @objc func zoomIn(_ sender: Any?) { web.pageZoom = min(web.pageZoom + 0.1, 3.0) }
    @objc func zoomOut(_ sender: Any?) { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func zoomReset(_ sender: Any?) { web.pageZoom = 1.0 }
    @objc func showLog() {
        let url = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Suntagma.log")
        NSWorkspace.shared.open(url)
    }
    @objc func showAbout(_ sender: Any?) { NSApp.orderFrontStandardAboutPanel(nil) }

    // MARK: menu
    func buildMenu() {
        let bar = NSMenu()
        func item(_ menu: NSMenu, _ title: String, _ sel: Selector?, _ key: String = "", _ mods: NSEvent.ModifierFlags = [.command], own: Bool = false) {
            let it = NSMenuItem(title: title, action: sel, keyEquivalent: key)
            it.keyEquivalentModifierMask = key.isEmpty ? [] : mods
            if own { it.target = self }
            menu.addItem(it)
        }
        func sub(_ title: String) -> NSMenu {
            let top = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            let m = NSMenu(title: title)
            top.submenu = m
            bar.addItem(top)
            return m
        }
        let app = sub("Suntagma")
        item(app, "About Suntagma", #selector(showAbout(_:)), own: true)
        app.addItem(.separator())
        item(app, "Hide Suntagma", #selector(NSApplication.hide(_:)), "h")
        item(app, "Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option])
        app.addItem(.separator())
        item(app, "Quit Suntagma", #selector(NSApplication.terminate(_:)), "q")

        let file = sub("File")
        item(file, "Open Folder…", #selector(chooseFolder(_:)), "o", own: true)
        item(file, "Volumes and Papers", #selector(showVolumes(_:)), "v", [.command, .shift], own: true)
        file.addItem(.separator())
        item(file, "Close Window", #selector(NSWindow.performClose(_:)), "w")

        let edit = sub("Edit")
        item(edit, "Undo", Selector(("undo:")), "z")
        item(edit, "Redo", Selector(("redo:")), "z", [.command, .shift])
        edit.addItem(.separator())
        item(edit, "Cut", #selector(NSText.cut(_:)), "x")
        item(edit, "Copy", #selector(NSText.copy(_:)), "c")
        item(edit, "Paste", #selector(NSText.paste(_:)), "v")
        item(edit, "Select All", #selector(NSText.selectAll(_:)), "a")

        let view = sub("View")
        item(view, "Back", #selector(goBack(_:)), "[", own: true)
        item(view, "Forward", #selector(goForward(_:)), "]", own: true)
        view.addItem(.separator())
        item(view, "Reload", #selector(reloadPage(_:)), "r", own: true)
        item(view, "Actual Size", #selector(zoomReset(_:)), "0", own: true)
        item(view, "Zoom In", #selector(zoomIn(_:)), "=", own: true)
        item(view, "Zoom Out", #selector(zoomOut(_:)), "-", own: true)

        let win = sub("Window")
        item(win, "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")
        item(win, "Zoom", #selector(NSWindow.performZoom(_:)))
        NSApp.windowsMenu = win

        let help = sub("Help")
        item(help, "Show log", #selector(showLog), own: true)
        NSApp.helpMenu = help
        NSApp.mainMenu = bar
    }

    // MARK: web view: navigation
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if let f = afterFirstLoad, ready, webView.url?.host == "127.0.0.1" {
            afterFirstLoad = nil
            openFolder(f)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = navigationAction.request.url, let scheme = u.scheme?.lowercased(), ["http", "https", "mailto"].contains(scheme),
           u.host != "127.0.0.1" && u.host != "localhost" {
            NSWorkspace.shared.open(u)                                      // other websites open in the browser
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let r = navigationResponse.response as? HTTPURLResponse,
           let cd = r.value(forHTTPHeaderField: "Content-Disposition"), cd.lowercased().contains("attachment") {
            decisionHandler(.download)
        } else if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }

    // MARK: downloads (Export)
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let dir = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first ?? FileManager.default.homeDirectoryForCurrentUser
        let name = suggestedFilename.isEmpty ? "download" : suggestedFilename
        let ext = (name as NSString).pathExtension
        let stem = (name as NSString).deletingPathExtension
        var dest = dir.appendingPathComponent(name)
        var n = 2
        while FileManager.default.fileExists(atPath: dest.path) {
            dest = dir.appendingPathComponent(ext.isEmpty ? "\(stem) \(n)" : "\(stem) \(n).\(ext)")
            n += 1
        }
        downloads[ObjectIdentifier(download)] = dest
        completionHandler(dest)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let u = downloads.removeValue(forKey: ObjectIdentifier(download)) { NSWorkspace.shared.activateFileViewerSelecting([u]) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads.removeValue(forKey: ObjectIdentifier(download))
        let a = NSAlert()
        a.messageText = "The download failed"
        a.informativeText = error.localizedDescription
        a.runModal()
    }

    // MARK: web view: dialogs and file pickers
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert()
        a.messageText = prompt
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        completionHandler(a.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let p = NSOpenPanel()
        p.allowsMultipleSelection = parameters.allowsMultipleSelection
        p.canChooseDirectories = parameters.allowsDirectories
        p.canChooseFiles = true
        completionHandler(p.runModal() == .OK ? p.urls : nil)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let u = navigationAction.request.url {
            if u.host == "127.0.0.1" || u.host == "localhost" { webView.load(navigationAction.request) } else { NSWorkspace.shared.open(u) }
        }
        return nil
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()

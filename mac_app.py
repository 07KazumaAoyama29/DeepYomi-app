"""AppKit entry point for the Finder bundle. The reader stays in the browser."""


def alert(title, detail):
    from AppKit import NSAlert, NSApplication

    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    dialog = NSAlert.alloc().init()
    dialog.setMessageText_(title)
    dialog.setInformativeText_(detail)
    dialog.addButtonWithTitle_("閉じる")
    dialog.runModal()


def run(url, cleanup, testing=False):
    import objc
    from AppKit import NSApplication, NSApplicationActivationPolicyRegular, NSMenu, NSWorkspace
    from Foundation import NSObject, NSURL

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)

    class DeepYomiDelegate(NSObject):
        @objc.IBAction
        def openReader_(self, sender):
            if testing:
                return
            try:
                opened = NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))
            except Exception:
                opened = False
            if not opened:
                alert("ブラウザを開けません", f"ブラウザで {url} を開いてください。")

        def applicationDidFinishLaunching_(self, notification):
            if testing:
                print("DeepYomi AppKit started", flush=True)
                app.performSelector_withObject_afterDelay_(b"terminate:", None, 5.0)
            else:
                self.openReader_(None)

        def applicationShouldHandleReopen_hasVisibleWindows_(self, application, visible):
            self.openReader_(None)
            return False

        def applicationWillTerminate_(self, notification):
            cleanup()
            if testing:
                print("DeepYomi AppKit stopped", flush=True)

    # NSApplication holds its delegate weakly. Retain it while the event loop runs.
    delegate = DeepYomiDelegate.alloc().init()
    app.setDelegate_(delegate)
    bar = NSMenu.alloc().initWithTitle_("DeepYomi")
    item = bar.addItemWithTitle_action_keyEquivalent_("DeepYomi", None, "")
    menu = NSMenu.alloc().initWithTitle_("DeepYomi")
    menu.addItemWithTitle_action_keyEquivalent_(
        "読書画面をブラウザで開く", b"openReader:", "o").setTarget_(delegate)
    menu.addItemWithTitle_action_keyEquivalent_(
        "DeepYomi を終了", b"terminate:", "q").setTarget_(app)
    item.setSubmenu_(menu)
    app.setMainMenu_(bar)
    app.run()

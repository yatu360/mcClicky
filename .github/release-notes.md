## Download

| Platform | File | Requirements |
|---|---|---|
| macOS | `ScreenWatcher-__VERSION__-macos-arm64.zip` | Apple Silicon Mac, macOS 15 or later |
| Windows | `ScreenWatcher-__VERSION__-windows-x64.zip` | Windows 10 or 11, 64-bit. Tesseract OCR is included. |

`SHA256SUMS.txt` lists the SHA-256 checksum of each file.

### First launch on macOS

1. Unzip the file and drag **ScreenWatcher.app** to **Applications**.
2. The app isn't notarised by Apple, so macOS blocks the first launch. Open **System Settings → Privacy & Security**, scroll down to the message about ScreenWatcher and click **Open Anyway**.
   - Alternatively, in Terminal: `xattr -dr com.apple.quarantine /Applications/ScreenWatcher.app`
3. When prompted, grant **Screen Recording** (required to see the screen) and **Accessibility** (required for real clicks). Then quit and reopen ScreenWatcher.

Text recognition uses Apple Vision, which is built into macOS. Tesseract is optional (`brew install tesseract`).

### First launch on Windows

1. Unzip the whole folder somewhere in your user folder, such as Documents, and run **ScreenWatcher.exe**. Keep the `_internal` folder next to it.
2. The executable isn't code-signed, so SmartScreen may show "Windows protected your PC". Click **More info → Run anyway**.

### Before turning on live clicking

ScreenWatcher starts in **dry-run** mode, which shows what it would click without clicking. Check the matches in **Monitoring area** first. Then click **Disable dry-run** on the Dashboard.

To stop instantly, click **Emergency stop** or press <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Esc</kbd>. On Windows that shortcut opens Task Manager instead, so set your own in **Settings → Shortcuts**.

### Known limitations

- **Image templates:** the rule editor doesn't show the **Template** field yet, so you can't create image-template rules in the app. Text rules work normally.
- **Windows:** the test suite and this build pass on GitHub's Windows machines. Real clicks on a physical Windows PC haven't been verified yet. Neither have multi-monitor setups with mixed scaling, or clicking into apps running as administrator.
- **Intel Macs:** there's no download yet. Intel Macs can run ScreenWatcher from source, but that hasn't been tested.


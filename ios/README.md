# Home Base for iPhone, iPad and Apple Watch

A SwiftUI app for talking to SidneyBot: sign in as yourself, chat, approve
requests, and get SidneyBot's notifications (check-ins, a kid's request
waiting for your OK). One project builds the iPhone/iPad app and a watch
app that runs on its own.

It talks to the Home Base server on the mini PC, so set that up first
(`docs/setup.md`), including https through Tailscale and, for
notifications, the Apple push key (step 6).

## What you need

- A Mac with Xcode 15 or newer (Xcode 16 is fine).
- Your Apple developer account signed in to Xcode (Xcode > Settings >
  Accounts).
- XcodeGen, which turns `project.yml` into the Xcode project:
  `brew install xcodegen` (needs Homebrew).

## First run

1. Open `project.yml` and change the three CHANGE ME settings:
   - `DEVELOPMENT_TEAM`: your Team ID (developer.apple.com > Account >
     Membership details).
   - `HOME_BASE_BUNDLE_ID`: a bundle id of your own, like
     `com.yourname.homebase`. Put the same value in the server's `.env`
     as `APNS_BUNDLE_ID`.
   - `HOME_BASE_SERVER`: the mini PC's https address from
     `tailscale serve status`, e.g. `https://mini-pc.tail1234.ts.net`.
2. Make the project and open it:

       cd ios
       xcodegen
       open HomeBase.xcodeproj

3. Pick the **HomeBase** scheme and an iPhone simulator, and press Run
   (⌘R). Your Mac needs Tailscale on for the simulator to reach the
   mini PC. Sign in with the name and password from `app.users`.
   The simulator can't get real push notifications; everything else works.
4. On your own iPhone: plug it in (or same Wi-Fi), pick it as the run
   destination, press Run. The first time, Xcode registers the phone and
   the app id, and turns on push for it from the entitlements file. On the
   phone you may need Settings > General > VPN & Device Management to
   trust your developer certificate, and Settings > Privacy & Security >
   Developer Mode.
5. Allow notifications when asked. On the mini PC,
   `.venv/bin/python -m app.push status` should now list your iPhone, and
   `.venv/bin/python -m app.push test Nic "Hi"` should buzz it.

Photos: the camera button next to the message box takes a photo or picks
up to 4 from the library. The first time you take one, iOS asks to use the
camera (the wording is `NSCameraUsageDescription` in `project.yml`). The
watch shows a photo as "Photo" but can't send one.

Run `xcodegen` again whenever you add a Swift file or change
`project.yml`. The generated `HomeBase.xcodeproj`, `Info.plist` and
entitlements files aren't committed; `project.yml` is the source.

## Getting it on everyone's devices

- **The boys' iPads and the other phones, the quick way:** plug each into the
  Mac and press Run, like step 4. Builds from Xcode with a paid developer
  account keep working for a year. They need Tailscale installed and
  signed in to your tailnet too.
- **TestFlight, for updates without cables:** in App Store Connect, add a
  new app with the same bundle id (that's your step: it creates the app
  record under your account). In Xcode: pick "Any iOS Device", then
  Product > Archive > Distribute App > TestFlight & App Store. Add family
  members as testers in App Store Connect; they install the TestFlight
  app and accept the invite. TestFlight builds use Apple's real push
  server; the server handles both kinds automatically.

### Nolan's watch

The watch app runs without an iPhone nearby, gets its own notifications
and signs in by itself, using the server address built in from
`HOME_BASE_SERVER` so nobody types a URL on a watch.

Two things to know:

- **Installing:** a watch paired to an iPhone gets the watch app when the
  phone app is installed. A watch on Family Setup (managed from a
  parent's phone, no iPhone of its own) is different: I couldn't confirm
  that Xcode or TestFlight can install a test build on one. Apple's
  documented way onto a Family Setup watch is the App Store, so this may
  wait until the app is on the App Store (it can be unlisted).
- **Reaching the server:** notifications come from Apple, so they reach
  the watch anywhere. But opening a chat or replying needs the server,
  and Apple Watch can't run Tailscale. Until the server is reachable
  outside Tailscale (Tailscale Funnel, or a hosted server later), the
  watch shows SidneyBot's notifications but can't load chats.

## How the code is laid out (a map for learning Swift)

`Shared/` is used by both the phone and the watch app:

- `Models.swift`: the server's JSON as Swift types. Shows `Codable`,
  optionals, computed properties, and an `enum` with associated values
  (`ChatEvent`, `JSONValue`) decoded by hand.
- `HomeBaseClient.swift`: every server call. Shows `async`/`await`,
  `throws`, generics (`send<Answer: Decodable>`), and reading a streamed
  reply line by line with `URLSession.bytes` and `AsyncThrowingStream`.
- `AppModel.swift`: who's signed in and where notifications lead.
  `@Observable` plus `@MainActor`: the views redraw when it changes.
- `ChatModel.swift`: one conversation's state; turns streamed events into
  bubbles. Note how the views never talk to the server directly.
- `Keychain.swift`: keeping the sign-in token in the Keychain.
- `Notifications.swift`: permission, the Approve/Decline buttons on a
  notification, and `#if os(watchOS)` for platform differences.

`HomeBase/` is the iPhone and iPad app:

- `HomeBaseApp.swift`: the entry point, and the small app delegate push
  notifications need.
- `Views/RootView.swift`: sign-in or the app, chosen by state.
- `Views/MainView.swift`: `NavigationSplitView` (two columns on iPad, a
  pushed list on iPhone), toolbars, sheets, pull to refresh.
- `Views/ChatView.swift`: the chat; `@State`, `@FocusState`,
  `ScrollViewReader`, Markdown in `Text`.
- `Views/ApprovalsView.swift`: parents' list of kids' requests.

`HomeBaseWatch/` is the watch app: `HomeBaseWatchApp.swift` (entry point
and delegate) and `WatchViews.swift` (the same features, drawn small).

Good first changes to try: the bubble colors in `ChatView.swift`, the
greeting on the sign-in screen, or a "Chats" count badge. SwiftUI's
canvas (Editor > Canvas) shows a view as you edit it once you add a
`#Preview { }` at the bottom of a view file.

## Not tested yet

This was written without a Mac, so it hasn't been compiled. Expect a
few small Xcode errors on the first build; they'll name the file and
line. The server side it talks to is tested (`tests/test_push.py`).

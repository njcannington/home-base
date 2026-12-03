import SwiftUI
import UserNotifications
import WatchKit

/// The watch app. It runs on its own (it doesn't need an iPhone nearby,
/// which matters for a watch on Family Setup): it signs in, gets its own
/// push token and talks to the server itself.
@main
struct HomeBaseWatchApp: App {
    // The watch's version of the app delegate: same idea as on the phone.
    @WKApplicationDelegateAdaptor(WatchDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup {
            WatchRootView()
                .environment(delegate.model)
        }
    }
}

@MainActor
final class WatchDelegate: NSObject, WKApplicationDelegate {
    let model = AppModel()
    private var notifications: NotificationHandler?

    func applicationDidFinishLaunching() {
        let handler = NotificationHandler(model: model)
        notifications = handler
        UNUserNotificationCenter.current().delegate = handler
        Notifications.registerCategories()
        Task { await model.refresh() }
    }

    func didRegisterForRemoteNotifications(withDeviceToken deviceToken: Data) {
        Task { await model.didReceivePushToken(deviceToken) }
    }

    func didFailToRegisterForRemoteNotificationsWithError(_ error: Error) {
        print("No push token: \(error.localizedDescription)")
    }
}

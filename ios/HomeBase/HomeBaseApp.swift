import SwiftUI
import UserNotifications

/// Where the app starts. `@main` marks the one entry point.
///
/// SwiftUI apps have no AppDelegate by default, but push notifications
/// still arrive through one (Apple hands the push token to
/// `application(_:didRegisterForRemoteNotificationsWithDeviceToken:)`),
/// so `@UIApplicationDelegateAdaptor` adds a small one.
@main
struct HomeBaseApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                // Every view below can read the shared model with
                // `@Environment(AppModel.self) private var app`.
                .environment(delegate.model)
        }
        .onChange(of: scenePhase) { _, phase in
            // Each time the app comes back to the front, check the sign-in.
            if phase == .active {
                Task { await delegate.model.refresh() }
            }
        }
    }
}

@MainActor
final class AppDelegate: NSObject, UIApplicationDelegate {
    // The delegate is made before any view, so it owns the shared model.
    let model = AppModel()
    private var notifications: NotificationHandler?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil)
        -> Bool
    {
        let handler = NotificationHandler(model: model)
        notifications = handler   // the center only keeps a weak reference
        UNUserNotificationCenter.current().delegate = handler
        Notifications.registerCategories()
        return true
    }

    func application(_ application: UIApplication,
                     didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { await model.didReceivePushToken(deviceToken) }
    }

    func application(_ application: UIApplication,
                     didFailToRegisterForRemoteNotificationsWithError error: Error) {
        // Most often: running in the Simulator without push, or the
        // Push Notifications capability is missing. The app works without it.
        print("No push token: \(error.localizedDescription)")
    }
}

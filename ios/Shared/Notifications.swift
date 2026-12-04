import Foundation
import UserNotifications
#if os(iOS)
import UIKit
#elseif os(watchOS)
import WatchKit
#endif

/// Notification setup shared by the iPhone/iPad app and the watch app.
///
/// `#if os(...)` picks code at build time: the watch build never sees the
/// UIKit lines and the phone build never sees the WatchKit ones.
enum Notifications {
    /// Matches the server's `category="APPROVAL"` (push.py).
    static let approvalCategory = "APPROVAL"
    static let approveAction = "APPROVE"
    static let declineAction = "DECLINE"

    /// What the server stores for this device.
    @MainActor static var platform: String {
        #if os(watchOS)
        return "watch"
        #else
        return UIDevice.current.userInterfaceIdiom == .pad ? "ipad" : "iphone"
        #endif
    }

    /// The buttons on a "Needs your OK" notification. Approving needs the
    /// device unlocked (`.authenticationRequired`), so nobody can approve
    /// from a locked phone left on the counter.
    static func registerCategories() {
        let approve = UNNotificationAction(identifier: approveAction, title: "Approve",
                                           options: [.authenticationRequired])
        let decline = UNNotificationAction(identifier: declineAction, title: "Decline",
                                           options: [.authenticationRequired, .destructive])
        let category = UNNotificationCategory(identifier: approvalCategory,
                                              actions: [approve, decline], intentIdentifiers: [])
        UNUserNotificationCenter.current().setNotificationCategories([category])
    }

    /// Asks once ("Home Base would like to send you notifications"), then
    /// asks Apple for a push token. The answer arrives in the app delegate.
    static func requestPermission() async {
        let granted = (try? await UNUserNotificationCenter.current()
            .requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        if granted {
            await MainActor.run { registerForRemote() }
        }
    }

    @MainActor static func registerForRemote() {
        #if os(iOS)
        UIApplication.shared.registerForRemoteNotifications()
        #elseif os(watchOS)
        WKApplication.shared().registerForRemoteNotifications()
        #endif
    }

    /// A notification made on the device itself, e.g. after approving
    /// from a notification's button.
    static func showLocal(title: String, body: String) async {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        let request = UNNotificationRequest(identifier: UUID().uuidString, content: content,
                                            trigger: nil)
        try? await UNUserNotificationCenter.current().add(request)
    }
}

/// Handles notifications while the app is open, and taps on them.
/// Both apps (phone and watch) hand this the same AppModel.
final class NotificationHandler: NSObject, UNUserNotificationCenterDelegate {
    let model: AppModel

    init(model: AppModel) {
        self.model = model
    }

    /// A notification arrived while the app is on screen: show it anyway.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions
    {
        [.banner, .list, .sound]
    }

    /// The notification, or one of its buttons, was tapped.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse) async {
        let info = response.notification.request.content.userInfo
        let callID = info["call_id"] as? Int
        // Pull out plain values first: `info` can't be passed to the main actor as is.
        let threadID = info["thread_id"] as? Int
        let action = response.actionIdentifier

        if action == UNNotificationDefaultActionIdentifier {
            await model.open(threadID: threadID, callID: callID)
        }
        if let callID, action == Notifications.approveAction || action == Notifications.declineAction {
            await model.decideFromNotification(callID: callID,
                                               approve: action == Notifications.approveAction)
        }
    }
}

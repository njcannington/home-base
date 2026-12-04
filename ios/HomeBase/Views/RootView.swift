import SwiftUI

/// Shows sign-in or the app, depending on whether someone's signed in.
/// Because AppModel is @Observable, signing in or out swaps the screen
/// by itself; nothing has to tell this view to redraw.
struct RootView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.member == nil {
            SignInView()
        } else {
            MainView()
        }
    }
}

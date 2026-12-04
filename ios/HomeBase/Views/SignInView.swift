import SwiftUI

struct SignInView: View {
    @Environment(AppModel.self) private var app

    // `@State` is a view's own memory: it survives redraws and changing it
    // redraws the view. Text fields bind to it with `$`.
    @State private var server = ""
    @State private var name = ""
    @State private var password = ""
    @State private var errorText: String?
    @State private var isSigningIn = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(spacing: 8) {
                        Image("Sidney")
                            .resizable()
                            .scaledToFit()
                            .frame(width: 120, height: 120)
                        Text("Home Base")
                            .font(.title.bold())
                        Text("Sign in with the name and password from the mini PC.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
                }

                Section {
                    TextField("Name", text: $name)
                        .textContentType(.username)
                        .textInputAutocapitalization(.words)
                        .autocorrectionDisabled()
                    SecureField("Password", text: $password)
                        .textContentType(.password)
                        .onSubmit(signIn)
                }

                Section {
                    TextField("https://mini-pc.your-tailnet.ts.net", text: $server)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Server")
                } footer: {
                    Text("Tailscale needs to be on to reach it.")
                }

                if let errorText {
                    Section {
                        Text(errorText).foregroundStyle(.red)
                    }
                }

                Section {
                    Button(action: signIn) {
                        if isSigningIn {
                            ProgressView().frame(maxWidth: .infinity)
                        } else {
                            Text("Sign in").frame(maxWidth: .infinity)
                        }
                    }
                    .disabled(name.isEmpty || password.isEmpty || server.isEmpty || isSigningIn)
                }
            }
        }
        .onAppear {
            // Start from the last address used, or the one built into the app.
            if server.isEmpty {
                server = app.serverURL?.absoluteString ?? AppModel.builtInServer
            }
        }
    }

    private func signIn() {
        // Buttons call plain functions; `Task { }` starts the async work.
        Task {
            isSigningIn = true
            errorText = nil
            do {
                try await app.signIn(server: server, name: name, password: password)
            } catch {
                errorText = error.localizedDescription
            }
            isSigningIn = false
        }
    }
}

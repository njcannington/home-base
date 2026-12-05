import PhotosUI
import SwiftUI
import UIKit

/// Makes a photo small enough to send: about 1600 points on the long side,
/// as a JPEG. That's as much as SidneyBot's model looks at anyway, and it keeps
/// the upload quick over Tailscale. (The server takes up to 5 MB a photo.)
enum PhotoShrinker {
    static let longSide: CGFloat = 1568

    static func jpeg(_ image: UIImage) -> Data? {
        let size = image.size
        let scale = min(1, longSide / max(size.width, size.height, 1))
        let target = CGSize(width: (size.width * scale).rounded(),
                            height: (size.height * scale).rounded())
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1   // pixels, not screen points
        // Drawing it again also turns the photo upright and HEIC into JPEG.
        let resized = UIGraphicsImageRenderer(size: target, format: format).image { _ in
            image.draw(in: CGRect(origin: .zero, size: target))
        }
        return resized.jpegData(compressionQuality: 0.85)
    }

    /// A photo picked from the library, shrunk; nil if it couldn't be read.
    static func jpeg(from item: PhotosPickerItem) async -> Data? {
        guard let data = try? await item.loadTransferable(type: Data.self),
              let image = UIImage(data: data) else { return nil }
        return jpeg(image)
    }
}

/// The camera, as a SwiftUI sheet. SwiftUI has no camera view of its own,
/// so this wraps UIKit's `UIImagePickerController`.
struct CameraPicker: UIViewControllerRepresentable {
    let onPhoto: (UIImage) -> Void
    @Environment(\.dismiss) private var dismiss

    static var isAvailable: Bool {
        UIImagePickerController.isSourceTypeAvailable(.camera)
    }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ picker: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    /// UIKit reports the photo to a delegate object; this passes it on.
    final class Coordinator: NSObject, UIImagePickerControllerDelegate,
        UINavigationControllerDelegate
    {
        let parent: CameraPicker

        init(_ parent: CameraPicker) { self.parent = parent }

        func imagePickerController(
            _ picker: UIImagePickerController,
            didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
        ) {
            if let image = info[.originalImage] as? UIImage { parent.onPhoto(image) }
            parent.dismiss()
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            parent.dismiss()
        }
    }
}

/// A photo in the conversation, on the sender's side. A photo sent from
/// this device shows from its bytes; a reopened one is fetched once.
struct PhotoBubble: View {
    @Environment(AppModel.self) private var app
    let imageID: Int?
    let data: Data?
    @State private var loaded: UIImage?

    var body: some View {
        HStack {
            Spacer(minLength: 48)
            Group {
                if let image = loaded ?? data.flatMap(UIImage.init(data:)) {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFit()
                } else {
                    Rectangle()
                        .fill(.fill.secondary)
                        .aspectRatio(4 / 3, contentMode: .fit)
                        .overlay { ProgressView() }
                }
            }
            .frame(maxWidth: 240, maxHeight: 320)
            .clipShape(RoundedRectangle(cornerRadius: 18))
            .accessibilityLabel("Photo")
        }
        .task(id: imageID) {
            guard data == nil, loaded == nil, let imageID, let client = app.client else { return }
            if let bytes = try? await client.image(imageID) { loaded = UIImage(data: bytes) }
        }
    }
}

/// Photos picked but not sent yet, above the message box. Tap × to drop one.
struct PhotoTray: View {
    @Binding var photos: [Data]

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(Array(photos.enumerated()), id: \.offset) { index, data in
                    if let image = UIImage(data: data) {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFill()
                            .frame(width: 64, height: 64)
                            .clipShape(RoundedRectangle(cornerRadius: 10))
                            .overlay(alignment: .topTrailing) {
                                Button {
                                    photos.remove(at: index)
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .symbolRenderingMode(.palette)
                                        .foregroundStyle(.white, .black.opacity(0.6))
                                }
                                .padding(2)
                                .accessibilityLabel("Remove photo")
                            }
                    }
                }
            }
        }
    }
}

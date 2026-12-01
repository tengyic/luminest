import SwiftUI

/// The arrangement of the shell around the same learning surfaces.
///
/// This is a *layout* preference, not a permission or a different product: every
/// surface stays reachable in both modes. Classic is the original page-per-media
/// workspace; Focus is the AI-native arrangement where the conversation is the page
/// and the other media are previewed inside it (NotebookLM-style).
///
/// Keeping the decision as a small pure enum means the navigation can be tested
/// without launching a window, and no view has to guess which destinations exist.
enum ShellMode: String, CaseIterable, Identifiable {
    case classic
    case focus

    var id: String { rawValue }
    var labelKey: String { "shell.mode.\(rawValue)" }
    var detailKey: String { "shell.mode.\(rawValue).detail" }

    static let defaultsKey = "luminfest.shellMode"

    /// A missing or stale value falls back to Classic: an existing learner's window
    /// must not rearrange itself after an upgrade, and the E2E journey identifiers
    /// that assume the labelled navigation remain valid by default.
    static func resolve(_ raw: String?) -> ShellMode {
        guard let raw else { return .classic }
        return ShellMode(rawValue: raw) ?? .classic
    }

    static var current: ShellMode {
        resolve(UserDefaults.standard.string(forKey: defaultsKey))
    }
}

/// Pure navigation facts shared by the shell and its tests.
enum WorkspaceLayout {
    /// Focus exposes exactly two destinations. Settings stays reachable as a button
    /// at the foot of the rail — it is a control surface, not a learning destination.
    static func destinations(for mode: ShellMode) -> [Page] {
        switch mode {
        case .classic: return Page.allCases.filter { $0 != .settings }
        case .focus: return [.today, .teacher]
        }
    }

    /// Stable identifiers. The Focus rail reuses the classic identifiers so an
    /// accessibility-driven journey does not need two dialects for the same page.
    static func identifier(for page: Page) -> String { "nav." + page.rawValue }
    static func compactIdentifier(for page: Page) -> String { "nav.compact." + page.rawValue }
}

/// The media that can be previewed beside a Focus conversation.
///
/// These are the same views the classic pages host — no second implementation of a
/// textbook, deck or board. A tab only controls *where* a surface is drawn.
enum FocusPanelTab: String, CaseIterable, Identifiable {
    case lesson
    case practice
    case board
    case map
    case library

    var id: String { rawValue }
    var titleKey: String { "focus.panel.\(rawValue)" }
    var icon: String {
        switch self {
        case .lesson: return "book.closed"
        case .practice: return "rectangle.on.rectangle"
        case .board: return "pencil.and.outline"
        case .map: return "point.3.connected.trianglepath.dotted"
        case .library: return "square.stack.3d.up"
        }
    }

    var title: String { L10n.t(titleKey) }
}

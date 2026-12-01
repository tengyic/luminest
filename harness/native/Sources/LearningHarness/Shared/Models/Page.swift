import Foundation

enum Page: String, CaseIterable, Identifiable {
    case today, studio, map, review, teacher, projects, insights, settings
    var id: String { rawValue }
    /// Localized through `L10n` rather than a switch over English literals.
    ///
    /// The sidebar, the window title and the `Learning` menu all render this one
    /// property, so a single lookup keeps three surfaces in step when the language
    /// changes — a switch here would leave the menu in English after a switch to Chinese.
    /// Keys are `nav.<case>`; see Localizable.strings.
    var title: String { L10n.t("nav.\(rawValue)") }
    var icon: String {
        switch self { case .today: return "sun.max"; case .studio: return "book.closed"; case .map: return "point.3.connected.trianglepath.dotted"; case .review: return "arrow.trianglehead.clockwise"; case .teacher: return "bubble.left.and.text.bubble.right"; case .projects: return "square.stack.3d.up"; case .insights: return "chart.xyaxis.line"; case .settings: return "slider.horizontal.3" }
    }
    /// Section eyebrows and one-line descriptions are learner-facing copy, so they go
    /// through the same table as `title`. Hard-coded English here was the reason a
    /// 简体中文 switch left every page heading in English while only the sidebar moved.
    var eyebrow: String { L10n.t("page.eyebrow.\(rawValue)") }
    var subtitle: String { L10n.t("page.subtitle.\(rawValue)") }
}

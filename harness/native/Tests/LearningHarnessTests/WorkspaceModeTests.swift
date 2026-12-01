import XCTest
@testable import LearningHarness

/// The layout and palette choices are preferences, not decoration: a wrong fallback
/// either hides a learning surface or makes text unreadable. These are pure tests so
/// a broken default is caught without launching a window or taking a screenshot.
final class WorkspaceModeTests: XCTestCase {

    // MARK: - Shell arrangement

    func testFocusModeExposesOnlyDashboardAndConversation() {
        let pages = WorkspaceLayout.destinations(for: .focus)
        XCTAssertEqual(pages, [.today, .teacher])
        XCTAssertFalse(pages.contains(.settings),
                       "settings stays a control at the foot of the rail, not a destination")
        for hidden in [Page.studio, .map, .review, .projects, .insights] {
            XCTAssertFalse(pages.contains(hidden),
                           "\(hidden.rawValue) belongs in the in-chat preview, not the sidebar")
        }
    }

    func testClassicModeKeepsEveryLearningDestination() {
        let pages = WorkspaceLayout.destinations(for: .classic)
        XCTAssertEqual(pages, Page.allCases.filter { $0 != .settings })
        XCTAssertTrue(pages.contains(.studio))
        XCTAssertTrue(pages.contains(.teacher))
    }

    func testUnknownLayoutFallsBackToClassic() {
        XCTAssertEqual(ShellMode.resolve(nil), .classic)
        XCTAssertEqual(ShellMode.resolve("focus"), .focus)
        XCTAssertEqual(ShellMode.resolve("a-layout-from-a-future-build"), .classic)
    }

    func testNavigationIdentifiersAreSharedAcrossModes() {
        for page in Page.allCases {
            XCTAssertEqual(WorkspaceLayout.identifier(for: page), "nav." + page.rawValue)
            XCTAssertEqual(WorkspaceLayout.compactIdentifier(for: page),
                           "nav.compact." + page.rawValue)
        }
    }

    // MARK: - In-chat preview

    func testEveryPreviewTabHasAnIconAndBilingualTitle() {
        XCTAssertEqual(FocusPanelTab.allCases.count, 5)
        for tab in FocusPanelTab.allCases {
            XCTAssertFalse(tab.icon.isEmpty, "\(tab.rawValue) needs an SF Symbol")
            for language in [AppLanguage.english, .simplifiedChinese] {
                let table = Localization.table(for: language)
                let title = table[tab.titleKey]
                XCTAssertNotNil(title, "\(language.rawValue) is missing \(tab.titleKey)")
                XCTAssertFalse((title ?? "").isEmpty)
                XCTAssertFalse(title?.contains(".") ?? true,
                               "\(language.rawValue) shows the raw key for \(tab.titleKey)")
            }
        }
    }

    func testFocusStringsExistInBothLanguages() {
        let keys = [
            "settings.section.workspace",
            "shell.mode.classic", "shell.mode.focus",
            "shell.mode.classic.detail", "shell.mode.focus.detail",
            "focus.chat.title", "focus.context.free", "focus.context.course",
            "focus.panel.title", "focus.panel.show", "focus.panel.hide",
            "focus.panel.board.empty",
        ]
        for language in [AppLanguage.english, .simplifiedChinese] {
            let table = Localization.table(for: language)
            for key in keys {
                XCTAssertNotNil(table[key], "\(language.rawValue) is missing \(key)")
            }
        }
    }

    // MARK: - Palette

    func testThemeChoicesResolveAndUpgradeOldLightValue() {
        XCTAssertEqual(AppearancePreference.resolve(nil), .system)
        XCTAssertEqual(AppearancePreference.resolve("system"), .system)
        XCTAssertEqual(AppearancePreference.resolve("paper"), .paper)
        XCTAssertEqual(AppearancePreference.resolve("morandi"), .morandi)
        XCTAssertEqual(AppearancePreference.resolve("dark"), .dark)
        // Pre-split builds stored "light" for the warm palette.
        XCTAssertEqual(AppearancePreference.resolve("light"), .morandi)
        XCTAssertEqual(AppearancePreference.resolve("garbage"), .system)
    }

    func testExplicitThesesDoNotFollowTheSystemAppearance() {
        XCTAssertNil(AppearancePreference.system.colorScheme)
        XCTAssertEqual(AppearancePreference.paper.colorScheme, .light)
        XCTAssertEqual(AppearancePreference.morandi.colorScheme, .light)
        XCTAssertEqual(AppearancePreference.dark.colorScheme, .dark)
        for option in AppearancePreference.allCases {
            for language in [AppLanguage.english, .simplifiedChinese] {
                XCTAssertNotNil(Localization.table(for: language)[option.labelKey],
                                "\(language.rawValue) is missing \(option.labelKey)")
            }
        }
    }

    /// The old dark mode was a green-tinted inversion of the warm light palette
    /// (background `0x101410`, surface `0x1A1F1A`). It measured "weird" because the
    /// hue lived in every surface, not in the accents. Assert a neutral ramp instead.
    func testDarkSurfacesAreNeutralCharcoal() {
        XCTAssertNotEqual(ThemeTokens.backgroundDark, 0x101410)
        XCTAssertNotEqual(ThemeTokens.surfaceDark, 0x1A1F1A)
        for hex in [ThemeTokens.backgroundDark, ThemeTokens.surfaceDark,
                    ThemeTokens.surfaceSubtleDark, ThemeTokens.mutedDark] {
            let channels = Self.channels(hex)
            let spread = channels.max()! - channels.min()!
            XCTAssertLessThanOrEqual(spread, 12,
                                     String(format: "0x%06X still carries a surface hue", hex))
        }
        // Text and structure keep three distinct levels, not one flat grey.
        XCTAssertGreaterThan(ThemeTokens.inkDark, ThemeTokens.secondaryDark)
        XCTAssertGreaterThan(ThemeTokens.secondaryDark, ThemeTokens.tertiaryDark)
        XCTAssertGreaterThan(ThemeTokens.tertiaryDark, ThemeTokens.backgroundDark)
    }

    func testPaperSurfacesAreWhiteOrNearWhite() {
        XCTAssertEqual(ThemeTokens.backgroundPaper, 0xFFFFFF)
        XCTAssertEqual(ThemeTokens.surfacePaper, 0xFFFFFF)
        for channel in Self.channels(ThemeTokens.surfaceSubtlePaper) {
            XCTAssertGreaterThanOrEqual(channel, 240)
        }
        XCTAssertLessThan(ThemeTokens.inkPaper, ThemeTokens.secondaryPaper)
    }

    private static func channels(_ hex: UInt32) -> [Int] {
        [Int((hex >> 16) & 0xFF), Int((hex >> 8) & 0xFF), Int(hex & 0xFF)]
    }
}

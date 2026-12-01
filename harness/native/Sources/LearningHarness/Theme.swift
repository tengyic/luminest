import SwiftUI
import AppKit

// MARK: - Adaptive colour resolution
//
// The palette used to be thirty-odd fixed sRGB literals. That is why there was no dark
// mode: every surface, border and text anchor was written for a 0xFBFAF6 background, so
// inverting the window left white cards on white text.
//
// Rather than duplicate the palette into a second enum (which drifts the moment someone
// edits one branch), each token becomes a dynamic `NSColor` that resolves per appearance
// and per contrast preference at draw time. Call sites keep reading `Palette.sage`; only
// the resolution changes. That is the difference between "add a dark theme" and "make the
// theme a function of the environment".

/// A colour that resolves differently in light, dark, and increased-contrast appearances.
///
/// - Parameters:
///   - light/dark: base sRGB values for the two appearances.
///   - hcLight/hcDark: optional stronger variants used only when the user has turned on
///     Increase Contrast. When omitted the base value is reused, which is correct for
///     decorative fills that carry no text.
func adaptiveColor(_ light: UInt32, _ dark: UInt32,
                   paper: UInt32? = nil,
                   hcLight: UInt32? = nil, hcDark: UInt32? = nil) -> Color {
    Color(nsColor: NSColor(name: nil) { appearance in
        let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        let increased = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let preference = AppearancePreference.current
        let hex: UInt32
        if preference == .paper {
            // Pure white is a choice, not a system appearance: it must hold even when
            // the Mac itself is in dark mode. Tokens without a paper override keep
            // their light value, which is already low-chroma enough for white.
            hex = paper ?? light
        } else if isDark {
            hex = increased ? (hcDark ?? dark) : dark
        } else {
            hex = increased ? (hcLight ?? light) : light
        }
        return NSColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255.0,
                       green: CGFloat((hex >> 8) & 0xFF) / 255.0,
                       blue: CGFloat(hex & 0xFF) / 255.0,
                       alpha: 1.0)
    })
}

/// The hairline highlight used on cards and artwork. It is white at 85% in light mode —
/// which becomes a glowing outline on a dark surface — so dark mode gets a much fainter
/// value instead of the same colour at the same alpha. On paper a white-on-white
/// highlight carries no information, so a grey hairline replaces it.
func adaptiveBorderHighlight() -> Color {
    Color(nsColor: NSColor(name: nil) { appearance in
        if AppearancePreference.current == .paper {
            return NSColor(srgbRed: 0.87, green: 0.88, blue: 0.87, alpha: 1.0)
        }
        let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        let increased = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let alpha: CGFloat = isDark ? (increased ? 0.34 : 0.14) : (increased ? 1.0 : 0.85)
        return NSColor(srgbRed: 1, green: 1, blue: 1, alpha: alpha)
    })
}

/// Named hex values for the three palettes, kept in one place so the dark scale can be
/// audited instead of eyeballed. The old dark tokens were a green-tinted inversion of
/// the Morandi light set (`0x101410` background, `0x1A1F1A` cards): every surface
/// leaned green while the accents stayed saturated, which is why dark mode read as
/// "weird" rather than as a second theme. Dark is now a near-neutral slate ramp; the
/// chromatic identity lives in the accents only.
enum ThemeTokens {
    // Paper: structural surfaces only. Accents reuse the light Morandi tones.
    static let backgroundPaper: UInt32 = 0xFFFFFF
    static let surfacePaper: UInt32 = 0xFFFFFF
    static let surfaceSubtlePaper: UInt32 = 0xF6F7F5
    static let inkPaper: UInt32 = 0x16191C
    static let secondaryPaper: UInt32 = 0x4C5258
    static let tertiaryPaper: UInt32 = 0x666D74
    static let linePaper: UInt32 = 0xE2E5E2
    static let mutedPaper: UInt32 = 0xF0F1EE

    // Dark: neutral charcoal/slate. Channel spread stays small on surfaces so a
    // learner with a colour-vision deficiency still gets a clean hierarchy.
    static let backgroundDark: UInt32 = 0x14161A
    static let surfaceDark: UInt32 = 0x1D2127
    static let surfaceSubtleDark: UInt32 = 0x262B32
    static let inkDark: UInt32 = 0xF2F4F7
    static let secondaryDark: UInt32 = 0xB9C0C9
    static let tertiaryDark: UInt32 = 0x929BA6
    static let lineDark: UInt32 = 0x3A414B
    static let mutedDark: UInt32 = 0x2C3035

    static let sageDark: UInt32 = 0x2B3D34
    static let forestDark: UInt32 = 0x7FC79A
    static let deepForestDark: UInt32 = 0xA8DDC0
    static let softForestDark: UInt32 = 0x92D0AC
    static let eucalyptusDark: UInt32 = 0x3C5547

    static let lavenderDark: UInt32 = 0x353046
    static let lavenderDeepDark: UInt32 = 0xB9B1EA
    static let peachDark: UInt32 = 0x40362F
    static let peachDeepDark: UInt32 = 0xE9A77F
    static let terracottaDark: UInt32 = 0xE38E72
    static let skyDark: UInt32 = 0x263540
    static let slateDark: UInt32 = 0x92BDCE
    static let oatDark: UInt32 = 0x39362E

    static let mossSoftDark: UInt32 = 0x323B28
    static let mossDeepDark: UInt32 = 0xB2C47D
    static let tealSoftDark: UInt32 = 0x233B39
    static let tealDeepDark: UInt32 = 0x71C5BC
    static let indigoSoftDark: UInt32 = 0x2B3047
    static let indigoDeepDark: UInt32 = 0x9FA9E5
    static let plumSoftDark: UInt32 = 0x3B2D43
    static let plumDeepDark: UInt32 = 0xC99BD8
    static let roseSoftDark: UInt32 = 0x442C34
    static let roseDeepDark: UInt32 = 0xE49BB2
    static let ochreSoftDark: UInt32 = 0x3D3726
    static let ochreDeepDark: UInt32 = 0xD9B669
    static let claySoftDark: UInt32 = 0x443026
    static let clayDeepDark: UInt32 = 0xE1A075
}

// MARK: - Typography
//
// Every fixed `.system(size: 13)` in the views ignores Dynamic Type: the window does not
// grow, so a learner who raises the text size gets clipped text instead of larger text.
// These tokens are built on semantic `Font.TextStyle` cases, which scale with the
// accessibility text size and reflow their containers.
enum Typography {
    static let body = Font.system(.body)
    static let bodyEmphasis = Font.system(.body, weight: .medium)
    static let callout = Font.system(.callout)
    static let footnote = Font.system(.footnote)
    static let caption = Font.system(.caption)
    static let captionEmphasis = Font.system(.caption, weight: .semibold)

    static let section = Font.system(.headline, design: .rounded, weight: .semibold)
    static let title = Font.system(.title3, design: .rounded, weight: .semibold)
    static let display = Font.system(.title2, design: .rounded, weight: .semibold)

    /// The small tracked-out label above a block ("TODAY'S FOCUS"). Caption-scale so it
    /// grows with the rest; tracking is applied at the call site because it is a design
    /// choice per heading, not a property of the token.
    static let eyebrow = Font.system(.caption2, design: .rounded, weight: .semibold)
}

// MARK: - Motion
//
// Reduce Motion is a system setting with a per-app override, and it must gate *decorative*
// motion only: a progress bar still needs to show progress, but a hovering card must not
// spring, drift or parallax. Returning `Animation?` makes the call site explicit —
// `withAnimation(LuminfestMotion.hover(reduceMotion: reduceMotion)) { ... }` compiles to
// "no animation" when the setting is on, rather than silently animating anyway.
enum LuminfestMotion {
    static func hover(reduceMotion: Bool) -> Animation? {
        reduceMotion ? nil : .spring(response: 0.26, dampingFraction: 0.74)
    }

    static func settle(reduceMotion: Bool) -> Animation? {
        reduceMotion ? nil : .spring(response: 0.32, dampingFraction: 0.78)
    }

    static func fade(reduceMotion: Bool, duration: Double = 0.18) -> Animation? {
        reduceMotion ? nil : .easeInOut(duration: duration)
    }

    /// Decorative ambience (breathing art, drifting mesh). Never animated under Reduce
    /// Motion — these carry no information, so freezing them loses nothing.
    static func ambient(reduceMotion: Bool, duration: Double = 2.8) -> Animation? {
        reduceMotion ? nil : .easeInOut(duration: duration).repeatForever(autoreverses: true)
    }
}

// MARK: - Text scale
//
// Backed by `.dynamicTypeSize`, not by a font multiplier: the former is the mechanism
// macOS accessibility expects, it clamps at the platform maximum, and it makes SwiftUI
// reflow containers instead of letting text overflow them.
enum TextScale: String, CaseIterable, Identifiable {
    case system
    case large
    case xLarge
    case xxLarge

    var id: String { rawValue }

    var dynamicTypeSize: DynamicTypeSize? {
        switch self {
        case .system: return nil
        case .large: return .large
        case .xLarge: return .xLarge
        case .xxLarge: return .xxLarge
        }
    }

    var labelKey: String { "settings.text.\(rawValue)" }
}

// MARK: - Appearance preference
//
// `system` must stay distinct from "light": a learner who sets the Mac to switch at sunset
// expects the app to follow, and collapsing that into a stored light/dark choice silently
// breaks the behaviour they configured.
enum AppearancePreference: String, CaseIterable, Identifiable {
    /// Follow macOS. The Morandi palette is used, resolved by the system appearance.
    case system
    /// A deliberately neutral, almost-only-white surface. Accents stay for meaning
    /// (actions, states), but every structural surface is white or a near-white grey.
    case paper
    /// The original warm Morandi surfaces, forced light even on a dark Mac.
    case morandi
    /// A neutral charcoal scale, not an inversion of the warm palette. See
    /// `ThemeTokens` for why the dark hues were rebuilt rather than flipped.
    case dark

    var id: String { rawValue }

    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .paper, .morandi: return .light
        case .dark: return .dark
        }
    }

    var labelKey: String { "settings.appearance.\(rawValue)" }

    static let defaultsKey = "luminfest.appearance"

    /// Resolve a stored value without ever handing a corrupt default to the renderer.
    ///
    /// Builds before the paper/morandi split wrote `"light"` for the warm palette. That
    /// value now maps to `.morandi` rather than silently becoming "match system", so a
    /// learner who chose light keeps a light window after the upgrade.
    static func resolve(_ raw: String?) -> AppearancePreference {
        guard let raw else { return .system }
        if raw == "light" { return .morandi }
        return AppearancePreference(rawValue: raw) ?? .system
    }

    /// Read at colour-resolution time by `adaptiveColor`, not captured by a view.
    /// A dynamic `NSColor` asks for its value on every draw, so this is what makes a
    /// theme change reach a card that was built before the preference changed.
    static var current: AppearancePreference {
        resolve(UserDefaults.standard.string(forKey: defaultsKey))
    }
}

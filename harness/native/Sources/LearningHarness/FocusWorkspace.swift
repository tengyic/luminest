import SwiftUI

/// Owns the one shared node board the Focus preview can open.
///
/// A board is per concept, and polling a board for a concept the learner has left is
/// both wasteful and misleading. The holder is a reference type so switching preview
/// tabs does not throw away the editor's undo history, but it is re-bound whenever
/// the selected concept changes.
@MainActor final class FocusBoardHolder: ObservableObject {
    @Published private(set) var board: BoardStore?
    private var boundConcept = ""

    func bind(_ store: AppStore) {
        let concept = store.selectedConcept
        guard !concept.isEmpty else {
            stop()
            return
        }
        guard boundConcept != concept else { return }
        board?.stopPolling()
        boundConcept = concept
        let fresh = BoardStore(api: store.api)
        board = fresh
        Task { await fresh.loadExisting(BoardStore.id(forConcept: concept)) }
        fresh.startPolling()
    }

    func stop() {
        board?.stopPolling()
        board = nil
        boundConcept = ""
    }
}

/// Mode B: the conversation is the window.
///
/// There are only two destinations — the dashboard and the chat — and every other
/// medium is a preview *inside* the chat. This is a rearrangement, not a second
/// implementation: each tab hosts the same view the classic pages host, so a lesson,
/// a deck or a board cannot disagree with the classic workspace about its content.
struct FocusShell: View {
    @EnvironmentObject var store: AppStore
    @Binding var showCourseAuthoring: Bool
    @AppStorage(ShellMode.defaultsKey) private var modeRaw = ShellMode.classic.rawValue
    /// Open by default: the preview is the point of this layout. It can be collapsed
    /// with one click when a learner wants an uninterrupted conversation.
    @AppStorage("luminfest.focusPanelExpanded") private var panelExpanded = true

    private var mode: ShellMode { ShellMode.resolve(modeRaw) }
    private var destinations: [Page] { WorkspaceLayout.destinations(for: .focus) }

    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 0) {
                rail
                Rectangle().fill(Palette.line).frame(width: 1)
                VStack(spacing: 0) {
                    header
                    if store.page == .today {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 18) {
                                Eyebrow(text: store.page.eyebrow, tint: Palette.forest)
                                GradientText(text: store.page.title, size: 30, weight: .semibold)
                                    .tracking(-1)
                                TodayView()
                            }
                            .padding(26)
                        }
                    } else if store.page == .settings {
                        // Settings is a control, not a learning destination: it still
                        // needs its own content, or the rail button would be a dead end.
                        ScrollView { SettingsPage().padding(26) }
                    } else {
                        FocusConversation(panelExpanded: $panelExpanded,
                                          narrow: geometry.size.width < 1180)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// Two destinations, not eight. Settings remains a control at the foot of the
    /// rail: hiding it entirely would strand the person trying to change the layout
    /// back, which is the one control this mode must never make unreachable.
    private var rail: some View {
        VStack(spacing: 0) {
            Image(systemName: "sun.max.fill")
                .font(.system(size: 21))
                .foregroundStyle(Palette.forest)
                .frame(height: 62)
                .accessibilityLabel(L10n.t("brand.name"))
            ForEach(destinations) { page in
                let selected = store.page == page
                Button { store.navigate(page) } label: {
                    VStack(spacing: 5) {
                        Image(systemName: page.icon)
                            .font(.system(size: 17))
                        Text(page.title)
                            .font(.system(size: 9, weight: selected ? .semibold : .medium))
                            .lineLimit(2)
                            .multilineTextAlignment(.center)
                    }
                    .foregroundStyle(selected ? Palette.forest : Palette.secondary)
                    .frame(width: 62, height: 58)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(selected ? Palette.sage.opacity(0.55) : Color.clear)
                    )
                }
                .buttonStyle(.plain)
                .accessibilityLabel(page.title)
                .accessibilityIdentifier(WorkspaceLayout.identifier(for: page))
                .help(page.title)
                .padding(.bottom, 6)
            }
            Spacer(minLength: 8)
            Button { store.navigate(.settings) } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 16))
                    .foregroundStyle(Palette.secondary)
                    .frame(width: 40, height: 40)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(Page.settings.title)
            .accessibilityIdentifier(WorkspaceLayout.identifier(for: .settings))
            .help(Page.settings.title)
            .padding(.bottom, 18)
        }
        .frame(width: 78)
        .frame(maxHeight: .infinity)
        .background(Palette.surfaceSubtle)
    }

    private var header: some View {
        HStack(spacing: 14) {
            Text(L10n.t("shell.header.space"))
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(Palette.ink)
            Spacer()
            HStack(spacing: 7) {
                Circle()
                    .fill(store.connected ? Palette.forest : Color.orange)
                    .frame(width: 6, height: 6)
                Text(L10n.t(store.connected ? "shell.header.connected" : "shell.header.offline"))
                    .font(.system(size: 11, weight: .medium))
            }
            .foregroundStyle(Palette.ink)
            .padding(.horizontal, 11).padding(.vertical, 7)
            .background(Palette.surface, in: Capsule())
            .overlay(Capsule().stroke(Palette.line, lineWidth: 0.8))

            Button { showCourseAuthoring = true } label: {
                Image(systemName: "square.and.pencil")
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("course.create")
            .help(L10n.t("shell.header.createCourse"))

            // The switch back is one click here, not a trip through Settings. No
            // lesson state is discarded: both shells read the same AppStore.
            Button {
                modeRaw = ShellMode.classic.rawValue
                if store.page == .today { store.navigate(.teacher) }
            } label: {
                Image(systemName: "rectangle.split.3x1")
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("shell.mode.switch")
            .help(L10n.t("shell.mode.classic"))

            Text(String(store.user.text("name", fallback: "Learner").prefix(1)).uppercased())
                .font(.system(size: 12, weight: .semibold))
                .frame(width: 30, height: 30)
                .background(
                    LinearGradient(colors: [Palette.lavender, Palette.peach],
                                   startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: Circle()
                )
                .overlay(Circle().stroke(Palette.line, lineWidth: 1))
        }
        .padding(.horizontal, 26)
        .frame(height: 62)
        .background(Palette.surface)
        .overlay(alignment: .bottom) { Rectangle().fill(Palette.line).frame(height: 1) }
    }
}

/// The chat column plus its in-session preview.
struct FocusConversation: View {
    @EnvironmentObject var store: AppStore
    @Binding var panelExpanded: Bool
    /// Below this width the preview would squeeze the composer, so it collapses and
    /// remains one click away in the context bar.
    var narrow: Bool
    @StateObject private var boardHolder = FocusBoardHolder()

    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 0) {
                VStack(alignment: .leading, spacing: 12) {
                    contextBar
                    TutorPanel(compact: false,
                               messageHeight: max(320, geometry.size.height - 236))
                        .frame(maxWidth: 720, maxHeight: .infinity, alignment: .top)
                }
                .padding(.horizontal, 26)
                .padding(.vertical, 16)
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                if panelExpanded && !narrow {
                    Rectangle().fill(Palette.line).frame(width: 1)
                    FocusSourcePanel(boardHolder: boardHolder, expanded: $panelExpanded)
                        .frame(width: min(470, max(340, geometry.size.width * 0.36)))
                        .transition(.move(edge: .trailing))
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .animation(.easeInOut(duration: 0.18), value: panelExpanded)
        }
        .onAppear { boardHolder.bind(store) }
        .onDisappear { boardHolder.stop() }
        .onChange(of: store.selectedConcept) { _, _ in boardHolder.bind(store) }
    }

    /// Free conversation is a first-class state: a learner can ask a question before
    /// choosing a course, and a teacher can open the chat without enrolling in one.
    private var contextBar: some View {
        HStack(spacing: 10) {
            Image(systemName: "bubble.left.and.text.bubble.right")
                .font(.system(size: 17))
                .foregroundStyle(Palette.forest)
            VStack(alignment: .leading, spacing: 3) {
                Text(L10n.t("focus.chat.title"))
                    .font(Typography.section)
                Text(store.selectedConcept.isEmpty
                     ? L10n.t("focus.context.free")
                     : L10n.t("focus.context.course") + " " + store.currentConcept["title"].string)
                    .font(Typography.caption)
                    .foregroundStyle(Palette.secondary)
            }
            Spacer(minLength: 8)
            Button {
                withAnimation(.easeInOut(duration: 0.18)) { panelExpanded.toggle() }
            } label: {
                Image(systemName: panelExpanded ? "sidebar.right" : "sidebar.left")
                    .font(.system(size: 14))
            }
            .buttonStyle(.plain)
            .foregroundStyle(Palette.forest)
            .accessibilityIdentifier("focus.panel.toggle")
            .help(panelExpanded ? L10n.t("focus.panel.hide") : L10n.t("focus.panel.show"))
        }
    }
}

/// NotebookLM-style source rail. Every tab is the existing page view, constrained to
/// a narrower column and wrapped in its own scroll so the conversation keeps its own.
struct FocusSourcePanel: View {
    @EnvironmentObject var store: AppStore
    @ObservedObject var boardHolder: FocusBoardHolder
    @Binding var expanded: Bool
    @State private var tab: FocusPanelTab = .lesson

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "doc.text.magnifyingglass")
                    .foregroundStyle(Palette.forest)
                Text(L10n.t("focus.panel.title"))
                    .font(.system(size: 12, weight: .semibold))
                Spacer()
                Button { withAnimation(.easeInOut(duration: 0.18)) { expanded = false } } label: {
                    Image(systemName: "xmark").font(.system(size: 11))
                }
                .buttonStyle(.plain)
                .foregroundStyle(Palette.secondary)
                .accessibilityIdentifier("focus.panel.close")
                .help(L10n.t("focus.panel.hide"))
            }
            .padding(.horizontal, 14)
            .frame(height: 46)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 4) {
                    ForEach(FocusPanelTab.allCases) { item in
                        ModeChip(title: item.title, icon: item.icon, isSelected: tab == item) {
                            tab = item
                        }
                    }
                }
                .padding(.horizontal, 10)
            }
            .padding(.vertical, 6)

            Divider().overlay(Palette.line)

            ScrollView {
                Group {
                    switch tab {
                    case .lesson: StudioView()
                    case .practice: FlashcardsView(store: store)
                    case .board: boardPreview
                    case .map: KnowledgeView()
                    case .library: ProjectsView()
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Palette.surfaceSubtle)
        .onAppear { boardHolder.bind(store) }
    }

    @ViewBuilder
    private var boardPreview: some View {
        if let board = boardHolder.board {
            BoardEditor(board: board, conceptID: store.selectedConcept)
        } else {
            VStack(spacing: 10) {
                Image(systemName: "pencil.and.outline")
                    .font(.system(size: 28))
                    .foregroundStyle(Palette.forest)
                Text(L10n.t("focus.panel.board.empty"))
                    .font(Typography.callout)
                    .foregroundStyle(Palette.secondary)
                    .multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity, minHeight: 240)
        }
    }
}

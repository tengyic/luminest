import XCTest
@testable import LearningHarness

/// The native half of the structured-visual contract: the node kind, the tool entry,
/// the runnable starter specs, and the catalog the gallery renders from.
final class VisualBoardTests: XCTestCase {

    func testVisualIsARecognisedBoardKind() {
        XCTAssertTrue(BoardKind.all.contains("visual"))
        XCTAssertFalse(BoardKind.ink.contains("visual"),
                       "a visual node is not ink and must not go through the pen path")
    }

    func testVisualToolMetadata() {
        let tool = BoardTool.visual
        XCTAssertEqual(tool.rawValue, "visual")
        XCTAssertEqual(tool.label, "Interactive visual")
        XCTAssertEqual(tool.shortcut, "U")
        XCTAssertEqual(tool.group, .content)
        XCTAssertNil(tool.nodeKind, "the gallery creates the node; a canvas gesture must not")
        XCTAssertTrue(BoardTool.allCases.contains(tool))
        // The shortcut must be unique: two tools owning "U" makes one unreachable.
        let owners = BoardTool.allCases.filter { $0.shortcut == "U" }
        XCTAssertEqual(owners.count, 1)
    }

    func testVisualNodeParsesFromBoardJSON() throws {
        let json = try JSON.make([
            "id": "node-1", "kind": "visual", "x": 100, "y": 120,
            "w": 560, "h": 360, "z": "a",
            "payload": ["type": "mafs", "title": "Parabola", "spec": ["curves": [["expr": "x^2"]]]],
        ])
        let node = BoardNode.parse(json)
        XCTAssertNotNil(node)
        XCTAssertEqual(node?.kind, "visual")
        XCTAssertEqual(node?.w, 560)
        XCTAssertEqual(node?.h, 360)
        XCTAssertEqual(node?.payload["type"].string, "mafs")
    }

    /// A starter spec must be parseable JSON *and* a JSON object, otherwise the gallery
    /// would offer an example that the backend always refuses.
    func testEveryStarterSpecIsAValidJSONObject() {
        let types = ["mafs", "plotly", "jsxgraph", "mathbox", "molecule", "desmos", "tikz", "tex", "svg"]
        for type in types {
            let text = VisualStarterSpec.text(for: type)
            let data = Data(text.utf8)
            let object = try? JSONSerialization.jsonObject(with: data)
            XCTAssertNotNil(object, "\(type): starter spec is not valid JSON")
            XCTAssertTrue(object is [String: Any], "\(type): starter spec is not an object")
        }
    }

    func testTikzStarterSpecCarriesRealTeXAfterJSONDecoding() throws {
        let data = Data(VisualStarterSpec.text(for: "tikz").utf8)
        let object = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        let source = try XCTUnwrap(object["source"] as? String)
        XCTAssertTrue(source.contains("\\begin{tikzpicture}"))
        XCTAssertTrue(source.contains("\\draw"))
    }

    /// The deck is the second surface that consumes generated visuals. A figure must
    /// decode into the same typed payload the editor paints as an image, with its label
    /// intact for the element rail and accessibility.
    func testDeckElementDecodesSanitizedSVGFigure() throws {
        let payload = Data("""
        {"id":"el-1","kind":"svg","x":10,"y":20,"w":400,"h":240,
         "svg":{"markup":"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><circle cx='5' cy='5' r='4'/></svg>","alt":"Fraction bar"}}
        """.utf8)
        let element = try JSONDecoder().decode(DeckElement.self, from: payload)
        XCTAssertEqual(element.kind, "svg")
        XCTAssertEqual(element.svg?.alt, "Fraction bar")
        XCTAssertTrue(element.svg?.markup.contains("<svg") == true)
        XCTAssertEqual(element.summary, "Fraction bar")
    }

    /// The model-authored path uses the same strict request the backend documents.
    /// A client that sends a `spec` with `mode=description` silently draws nothing, so
    /// pin the exact envelope here.
    func testWhiteboardDrawRequestUsesDescriptionProtocol() throws {
        let body = WhiteboardDrawWire.body(type: "svg", description: "fraction bar",
                                           w: 600, h: 400, id: "fig-123")
        XCTAssertEqual(Set(body.keys), Set(["id", "region", "content"]))
        XCTAssertEqual(body["id"] as? String, "fig-123")
        XCTAssertEqual(body["region"] as? String, "scratch")
        let content = try XCTUnwrap(body["content"] as? [String: Any])
        XCTAssertEqual(Set(content.keys),
                       Set(["type", "mode", "description", "w", "h"]))
        XCTAssertEqual(content["type"] as? String, "svg")
        XCTAssertEqual(content["mode"] as? String, "description")
        XCTAssertEqual(content["description"] as? String, "fraction bar")
        let generatedID = WhiteboardDrawWire.requestID()
        XCTAssertEqual(generatedID.count, 40)
        XCTAssertTrue(generatedID.hasPrefix("fig-"))
    }

    /// A DRAWN result becomes editable JSON in the gallery, not an opaque blob: the
    /// teacher must be able to inspect the markup before it reaches the lesson board.
    func testWhiteboardDrawResultBecomesEditableSpec() throws {
        let result = try JSON.make([
            "status": "DRAWN", "code": "DRAWN",
            "payload": [
                "type": "svg", "title": "Four equal parts",
                "spec": ["markup": "<svg viewBox='0 0 10 10'><rect x='1' y='1' width='4' height='8'/></svg>"],
            ],
        ])
        let proposal = try WhiteboardDrawWire.proposal(from: result).get()
        XCTAssertEqual(proposal.title, "Four equal parts")
        XCTAssertEqual(proposal.spec["markup"] as? String,
                       "<svg viewBox='0 0 10 10'><rect x='1' y='1' width='4' height='8'/></svg>")
        XCTAssertNotNil(WhiteboardDrawWire.jsonText(proposal.spec))
    }

    /// UNRESOLVED / REFUSED are product states with a 200 response. Turning one into a
    /// blank diagram would hide a billing or sanitizer problem from the teacher.
    func testWhiteboardDrawRefusalIsNotTurnedIntoADiagram() throws {
        let result = try JSON.make([
            "status": "UNRESOLVED", "code": "EXTERNAL_PROVIDER_UNAVAILABLE",
            "blocking": ["description could not be resolved into a faithful spec"],
        ])
        switch WhiteboardDrawWire.proposal(from: result) {
        case .success:
            XCTFail("a refusal must never produce a figure")
        case .failure(let error):
            XCTAssertTrue(error.message.contains("EXTERNAL_PROVIDER_UNAVAILABLE"))
            XCTAssertTrue(error.message.contains("faithful spec"))
        }
    }

    func testCatalogIsLoadedFromTheBundledResources() throws {
        let root = VisualResources.root
        XCTAssertNotNil(root, "Visuals/ must be present in the resource bundle")
        let catalog = VisualCatalog.load(from: root)
        XCTAssertEqual(catalog.version, 1)
        XCTAssertEqual(Set(catalog.types.keys), Set([
            "mafs", "plotly", "jsxgraph", "mathbox", "molecule", "desmos", "tikz", "tex", "svg",
        ]))
        XCTAssertEqual(Set(catalog.order), Set(catalog.types.keys))
        XCTAssertEqual(catalog.types["desmos"]?.provider, "external")
        XCTAssertEqual(catalog.types["desmos"]?.requires, "desmosApiKey")
        XCTAssertEqual(catalog.types["tikz"]?.requires, "tikzAssets")
        for type in catalog.order {
            XCTAssertTrue(catalog.types[type]?.isAvailable == true, "\(type) is not available")
            XCTAssertFalse(catalog.types[type]?.specKeys.isEmpty ?? true)
            XCTAssertGreaterThan(catalog.types[type]?.size.width ?? 0, 0)
        }
    }

    func testTikzAssetsAreReallyInsideTheBundle() {
        // The renderer fetches a WASM engine with fetch(); a bundle that omits it would
        // fail only when a learner tried to use TikZ. Fail here instead.
        XCTAssertTrue(VisualResources.hasTikzAssets)
    }

    func testSchemeHandlerServesOnlyBundledFiles() throws {
        let root = try XCTUnwrap(VisualResources.root)
        XCTAssertTrue(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("index.html").path))
        XCTAssertTrue(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("visuals.bundle.js").path))
        XCTAssertEqual(VisualResources.mime(for: "wasm"), "application/wasm")
        XCTAssertEqual(VisualResources.mime(for: "gz"), "application/gzip")
    }
}

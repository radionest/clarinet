// Unit tests for `components/workflow_graph.gleam`.
// The per-trigger label mapping is a flat 6-branch `case` worth pinning so
// future enum additions can't silently drop a label. The SVG markup itself
// is pinned via `element.to_string`, so raw-attribute → typed-helper
// migrations can't silently change the rendered output.

import api/workflow_models.{
  type WorkflowGraph, CreateRecordEdge, PipelineNode, Position, RecordTypeNode,
  TriggerNone, TriggerOnCreated, TriggerOnDataUpdate, TriggerOnFileChange,
  TriggerOnFileUpdate, TriggerOnStatus, WorkflowEdge, WorkflowGraph,
  WorkflowNode,
}
import components/workflow_graph.{type ViewTransform}
import gleam/option.{None, Some}
import gleeunit
import gleeunit/should
import lustre/element

type Msg {
  NodeClicked(String)
  EdgeClicked(String)
  PanZoomed(ViewTransform)
}

pub fn main() {
  gleeunit.main()
}

pub fn trigger_label_on_status_with_value_test() {
  workflow_graph.trigger_label_text(TriggerOnStatus, Some("finished"))
  |> should.equal("on status: finished")
}

pub fn trigger_label_on_status_without_value_test() {
  workflow_graph.trigger_label_text(TriggerOnStatus, None)
  |> should.equal("on any status")
}

pub fn trigger_label_on_data_update_test() {
  workflow_graph.trigger_label_text(TriggerOnDataUpdate, None)
  |> should.equal("on data update")
}

pub fn trigger_label_on_file_change_test() {
  workflow_graph.trigger_label_text(TriggerOnFileChange, None)
  |> should.equal("on file change")
}

pub fn trigger_label_on_file_update_test() {
  workflow_graph.trigger_label_text(TriggerOnFileUpdate, None)
  |> should.equal("on file update")
}

pub fn trigger_label_on_created_test() {
  workflow_graph.trigger_label_text(TriggerOnCreated, None)
  |> should.equal("on created")
}

pub fn trigger_label_none_returns_empty_test() {
  // TriggerNone → empty string ⇒ `edge_labels` suppresses the row entirely.
  workflow_graph.trigger_label_text(TriggerNone, None)
  |> should.equal("")
}

fn sample_graph() -> WorkflowGraph {
  WorkflowGraph(
    nodes: [
      WorkflowNode(
        id: "rt-1",
        kind: RecordTypeNode,
        label: "Record type A",
        position: Position(x: 10.0, y: 20.0),
        expandable: False,
        expanded: False,
      ),
      WorkflowNode(
        id: "pl-2",
        kind: PipelineNode,
        label: "Pipeline B",
        position: Position(x: 300.0, y: 80.0),
        expandable: True,
        expanded: False,
      ),
    ],
    edges: [
      WorkflowEdge(
        id: "e-1",
        from_node: "rt-1",
        to_node: "pl-2",
        kind: CreateRecordEdge,
        trigger_kind: TriggerOnCreated,
        trigger_value: None,
        label: Some("creates"),
        condition_summary: Some("if status == draft"),
        firings: [],
      ),
    ],
    width: 400.0,
    height: 200.0,
  )
}

// Pins the full `element.to_string` of a rendered graph: typed SVG
// attribute helpers must render byte-identical markup to the raw
// `attribute.attribute` calls they replaced. The only intentional textual
// delta is `viewBox` gaining `.0` suffixes (`float.to_string` in Lustre's
// `view_box`), which SVG parses identically.
pub fn render_to_string_is_pinned_test() {
  let expected =
    "<svg xmlns=\"http://www.w3.org/2000/svg\" class=\"workflow-svg\" preserveAspectRatio=\"xMidYMid meet\" viewBox=\"0.0 0.0 400.0 200.0\"><defs><marker id=\"workflow-arrow\" markerHeight=\"8\" markerWidth=\"8\" orient=\"auto\" refX=\"9\" refY=\"0\" viewBox=\"0.0 -5.0 10.0 10.0\"><path class=\"workflow-edge-arrow\" d=\"M0,-5L10,0L0,5Z\"></path></marker></defs><g transform=\"translate(0.0 0.0) scale(1.0)\"><g class=\"workflow-edges\"><g class=\"workflow-edge workflow-edge--create-record workflow-edge--potential\"><title>creates</title><path class=\"workflow-edge-hitbox\" d=\"M210.0 50.0 L300.0 110.0\"></path><path d=\"M210.0 50.0 L300.0 110.0\" marker-end=\"url(#workflow-arrow)\"></path><g><text class=\"workflow-edge-label\" x=\"255.0\" y=\"72.0\">on created</text><text class=\"workflow-edge-label workflow-edge-label--condition\" x=\"255.0\" y=\"84.0\">if status == draft</text></g></g></g><g class=\"workflow-nodes\"><g class=\"workflow-node workflow-node--record-type\"><title>rt-1</title><rect height=\"60.0\" rx=\"6\" ry=\"6\" width=\"200.0\" x=\"10.0\" y=\"20.0\"></rect><text text-anchor=\"middle\" x=\"110.0\" y=\"55.0\">Record type A</text></g><g class=\"workflow-node workflow-node--pipeline\"><title>pl-2</title><rect height=\"60.0\" rx=\"6\" ry=\"6\" width=\"200.0\" x=\"300.0\" y=\"80.0\"></rect><text text-anchor=\"middle\" x=\"400.0\" y=\"115.0\">▸ Pipeline B</text></g></g></g></svg>"
  workflow_graph.render(
    sample_graph(),
    workflow_graph.identity(),
    None,
    None,
    workflow_graph.Handlers(
      on_node_click: NodeClicked,
      on_edge_click: EdgeClicked,
      on_pan_zoom: PanZoomed,
    ),
  )
  |> element.to_string
  |> should.equal(expected)
}

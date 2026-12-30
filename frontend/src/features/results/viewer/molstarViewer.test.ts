import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { Structure } from "molstar/lib/mol-model/structure";
import { PluginStateObject } from "molstar/lib/mol-plugin-state/objects";
import { StateTransforms } from "molstar/lib/mol-plugin-state/transforms";
import { PluginUIContext } from "molstar/lib/mol-plugin-ui/context";
import { DefaultPluginUISpec } from "molstar/lib/mol-plugin-ui/spec";
import { SuperpositionControls } from "molstar/lib/mol-plugin-ui/structure/superposition";
import { expect, it, vi } from "vitest";

import { createDefaultDraft } from "@/features/creator/modelDraft";
import { buildPreview, readPreviewSource } from "@/features/creator/previewStructure";

import { createMolstarViewer } from "./molstarViewer";

vi.mock("molstar/lib/mol-plugin-ui", () => ({
  createPluginUI: vi.fn(),
}));

async function createTestPlugin() {
  const { createPluginUI } = await import("molstar/lib/mol-plugin-ui");
  const plugin = new PluginUIContext(DefaultPluginUISpec());
  await plugin.init();
  vi.mocked(createPluginUI).mockResolvedValue(plugin);
  return plugin;
}

it.each([
  ["rnacomposer_example1.pdb", "uploaded"],
  ["1EHZ.pdb", "1EHZ"],
  ["1EHZ.cif", "1EHZ"],
])(
  "uses the filename only when %s lacks an entry ID",
  async (file, expected) => {
    const plugin = await createTestPlugin();
    try {
      await createMolstarViewer(document.createElement("div"), [
        {
          id: "reference",
          label: "uploaded",
          data: readFileSync(
            resolve(import.meta.dirname, "../../../../../tests/data", file),
            "utf8",
          ),
          format: file.endsWith(".pdb") ? "pdb" : "mmcif",
          color: 0x047857,
          isCoarse: false,
        },
      ]);
      const [model] = plugin.managers.structure.hierarchy.current.models;
      expect(model?.cell.obj?.data.entry).toBe(expected);
    } finally {
      plugin.dispose();
    }
  },
  20000,
);

it("keeps DNA gray inside an RNA chain", async () => {
  const plugin = await createTestPlugin();
  try {
    const viewer = await createMolstarViewer(document.createElement("div"), [
      {
        id: "reference",
        format: "pdb",
        data: `ATOM      1  P     A A   1       0.000   0.000   0.000  1.00  0.00           P
ATOM      2  P    DC A   2       5.000   0.000   0.000  1.00  0.00           P
ATOM      3  P     U A   3      10.000   0.000   0.000  1.00  0.00           P
END`,
        color: 0x047857,
        isCoarse: false,
      },
    ]);
    await viewer.setColorMode("reference", "element-symbol");
    const visible = plugin.state.data
      .selectQ((q) => q.ofType(PluginStateObject.Molecule.Structure.Representation3D))
      .filter((cell) => !cell.state.isHidden);
    expect(visible).toHaveLength(2);
    const dna = visible.find((cell) => cell.obj?.data.sourceData.elementCount === 1);
    expect(dna?.params?.values).toMatchObject({
      colorTheme: { name: "uniform", params: { value: 0xb8bec6 } },
    });
    const rna = visible.find((cell) => cell.obj?.data.sourceData.elementCount === 2);
    expect(rna?.params?.values).toMatchObject({
      colorTheme: { name: "element-symbol" },
    });
  } finally {
    plugin.dispose();
  }
}, 20000);

it("keeps proteins gray when coloring RNA by sequence in 2F8S", async () => {
  const plugin = await createTestPlugin();
  try {
    const viewer = await createMolstarViewer(document.createElement("div"), [
      {
        id: "reference",
        data: readFileSync(
          resolve(import.meta.dirname, "../../../../../app/static/presets/2F8S.cif"),
          "utf8",
        ),
        format: "mmcif",
        color: 0x047857,
        isCoarse: false,
      },
    ]);
    await viewer.setColorMode("reference", "sequence-id");
    await viewer.setRepresentation("reference", "cartoon");
    const visible = plugin.state.data
      .selectQ((q) => q.ofType(PluginStateObject.Molecule.Structure.Representation3D))
      .filter((cell) => !cell.state.isHidden);
    expect(visible).toHaveLength(2);
    const rna = visible.find((cell) => cell.obj?.data.sourceData.elementCount === 930);
    const protein = visible.find(
      (cell) => cell.obj?.data.sourceData.elementCount === 5864,
    );
    expect(rna?.params?.values).toMatchObject({
      type: { name: "cartoon" },
      colorTheme: {
        name: "sequence-id",
        params: { list: { kind: "interpolate", colors: [0xdc2626, 0x2563eb] } },
      },
    });
    expect(protein?.params?.values).toMatchObject({
      colorTheme: { name: "uniform", params: { value: 0xb8bec6 } },
    });
  } finally {
    plugin.dispose();
  }
}, 20000);

it("superposes the input and CG structures through Molstar controls", async () => {
  const plugin = await createTestPlugin();
  const source = await readPreviewSource(
    readFileSync(
      resolve(import.meta.dirname, "../../../../../app/static/presets/1EHZ.cif"),
      "utf8",
    ),
  );
  const preview = buildPreview(createDefaultDraft(), source.residues, "all");
  try {
    const viewer = await createMolstarViewer(document.createElement("div"), [
      {
        id: "reference",
        data: preview.reference,
        format: "mmcif",
        color: 0x0091c9,
        isCoarse: false,
      },
      {
        id: "coarse",
        data: preview.coarse,
        format: "mmcif",
        color: 0xd89425,
        isCoarse: true,
      },
    ]);
    expect(viewer.failedStructures).toEqual([]);
    const structures = plugin.managers.structure.hierarchy.current.structures;
    expect(structures).toHaveLength(2);
    for (const entry of structures) {
      const structure = entry.components[0]?.cell.obj?.data ?? entry.cell.obj?.data;
      if (!structure) throw new Error("Missing loaded structure");
      plugin.managers.structure.selection.fromLoci(
        "add",
        Structure.toStructureElementLoci(structure),
      );
    }
    const controls = new SuperpositionControls({}, plugin);
    vi.spyOn(controls, "cameraReset").mockResolvedValue(undefined);
    controls.state.options = {
      ...controls.state.options,
      traceOnly: false,
      alignSequences: false,
    };
    expect(controls.chainEntries).toHaveLength(2);
    await controls.superposeChains();
    expect(
      plugin.state.data.selectQ((query) =>
        query.root
          .subtree()
          .withTransformer(StateTransforms.Model.TransformStructureConformation),
      ),
    ).toHaveLength(1);
  } finally {
    plugin.dispose();
  }
}, 20000);

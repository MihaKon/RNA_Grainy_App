import "molstar/build/viewer/molstar.css";
import "./molstarOverrides.css";

import { RNAComponentTypeNames } from "molstar/lib/mol-model/structure/model/types";
import { PluginConfig } from "molstar/lib/mol-plugin/config";
import type { BuiltInTrajectoryFormat } from "molstar/lib/mol-plugin-state/formats/trajectory";
import { StructureSelectionQueries as Q } from "molstar/lib/mol-plugin-state/helpers/structure-selection-query";
import { createPluginUI } from "molstar/lib/mol-plugin-ui";
import type { PluginUIContext } from "molstar/lib/mol-plugin-ui/context";
import { renderReact18 } from "molstar/lib/mol-plugin-ui/react18";
import { DefaultPluginUISpec } from "molstar/lib/mol-plugin-ui/spec";
import { MolScriptBuilder as MS } from "molstar/lib/mol-script/language/builder";
import type { StateObjectSelector } from "molstar/lib/mol-state";
import { Color } from "molstar/lib/mol-util/color";

import { MolstarViewportControls } from "./MolstarViewportControls";

export type StructureId = "reference" | "coarse";
export type RepresentationType = "ball-and-stick" | "cartoon" | "backbone";
export type ColorMode =
  "uniform" | "element-symbol" | "chain-id" | "residue-name" | "sequence-id";

export interface StructureInput {
  id: StructureId;
  label?: string;
  data: string;
  format: BuiltInTrajectoryFormat;
  color: number;
  isCoarse: boolean;
}

export interface MolstarViewer {
  readonly failedStructures: readonly StructureId[];
  readonly hasNonPolymer: boolean;
  setVisibility(id: StructureId, visible: boolean): void;
  setNonPolymerVisibility(visible: boolean): void;
  setRepresentation(id: StructureId, type: RepresentationType): Promise<void>;
  setColorMode(id: StructureId, colorMode: ColorMode): Promise<void>;
  replaceStructure(input: StructureInput): Promise<void>;
  dispose(): void;
}

type StructureSelector = Awaited<
  ReturnType<PluginUIContext["builders"]["structure"]["createStructure"]>
>;

interface ViewerComponent {
  type: "rna" | "other-polymer" | "unknown" | (typeof NON_POLYMER_TYPES)[number];
  selector: StructureSelector;
  representation?: StateObjectSelector;
}

function isNonPolymer(component: ViewerComponent) {
  return component.type !== "rna" && component.type !== "other-polymer";
}

interface StructureEntry {
  dataRef: string;
  components: ViewerComponent[];
  representationType: RepresentationType;
  colorMode: ColorMode;
  color: number;
  isCoarse: boolean;
  visible: boolean;
}

const IS_POLYMER = MS.core.rel.eq([MS.ammp("entityType"), "polymer"]);
const IS_RNA = MS.core.set.has([
  MS.set(...RNAComponentTypeNames),
  MS.ammp("chemCompType"),
]);
const RNA_EXPRESSION = MS.struct.generator.atomGroups({
  "entity-test": IS_POLYMER,
  "residue-test": IS_RNA,
});
const OTHER_POLYMER_EXPRESSION = MS.struct.generator.atomGroups({
  "entity-test": IS_POLYMER,
  "residue-test": MS.core.logic.not([IS_RNA]),
});
const NON_POLYMER_EXPRESSION = MS.struct.generator.atomGroups({
  "entity-test": MS.core.logic.not([IS_POLYMER]),
});

const NON_POLYMER_TYPES = ["ligand", "branched", "water", "ion", "lipid"] as const;

const UNKNOWN_EXPRESSION = MS.struct.modifier.exceptBy({
  0: MS.struct.generator.all(),
  by: MS.struct.combinator.merge([
    Q.ligandPlusConnected.expression,
    Q.branchedPlusConnected.expression,
    Q.water.expression,
    Q.ion.expression,
    Q.lipid.expression,
  ]),
});

function colorProps(mode: ColorMode, color: number) {
  if (mode === "uniform") {
    return { color: mode, colorParams: { value: Color(color) } };
  }
  if (mode === "sequence-id") {
    return {
      color: mode,
      colorParams: {
        list: {
          kind: "interpolate" as const,
          colors: [Color(0xdc2626), Color(0x2563eb)],
        },
      },
    };
  }
  return { color: mode };
}

export async function createMolstarViewer(
  target: HTMLElement,
  structures: readonly StructureInput[],
): Promise<MolstarViewer> {
  const plugin = await createPluginUI({
    target,
    render: renderReact18,
    spec: {
      ...DefaultPluginUISpec(),
      components: {
        viewport: {
          controls: MolstarViewportControls,
        },
      },
      layout: {
        initial: { isExpanded: false, showControls: false },
      },
      canvas3d: {
        renderer: { backgroundColor: Color(0xffffff) },
      },
      config: [
        [PluginConfig.Viewport.ShowExpand, true],
        [PluginConfig.Viewport.ShowSelectionMode, true],
        [PluginConfig.Viewport.ShowAnimation, false],
        [PluginConfig.Viewport.ShowTrajectoryControls, true],
        [PluginConfig.Viewport.ShowXR, "never"],
      ],
    },
  });

  const entries = new Map<StructureId, StructureEntry>();
  const visibility = new Map<StructureId, boolean>();

  const getEntry = (id: StructureId): StructureEntry => {
    const entry = entries.get(id);
    if (!entry) throw new Error(`Unknown structure: ${id}`);
    return entry;
  };

  let nonPolymerVisible = false;

  const setHidden = (
    representation: StateObjectSelector | undefined,
    hidden: boolean,
  ) => {
    if (!representation) return;
    plugin.state.data.updateCellState(representation.ref, { isHidden: hidden });
  };

  const applyVisibility = (entry: StructureEntry) => {
    for (const component of entry.components) {
      setHidden(
        component.representation,
        !entry.visible || (isNonPolymer(component) && !nonPolymerVisible),
      );
    }
  };

  const updateRepresentation = async (
    id: StructureId,
    representationType: RepresentationType,
    colorMode: ColorMode,
  ) => {
    const entry = getEntry(id);
    for (const component of entry.components) {
      component.representation =
        await plugin.builders.structure.representation.addRepresentation(
          component.selector,
          {
            type: isNonPolymer(component) ? "ball-and-stick" : representationType,
            typeParams: entry.isCoarse ? { excludeTypes: ["computed"] } : {},
            ...(component.type === "rna"
              ? colorProps(colorMode, entry.color)
              : colorProps("uniform", 0xb8bec6)),
          },
          { tag: `rnagrainy-${id}-${component.type}-representation` },
        );
    }

    entry.representationType = representationType;
    entry.colorMode = colorMode;
    applyVisibility(entry);
  };

  const loadStructure = async (input: StructureInput) => {
    const data = await plugin.builders.data.rawData(
      { data: input.data, label: input.label ?? input.id },
      { state: { isGhost: true } },
    );
    try {
      const trajectory = await plugin.builders.structure.parseTrajectory(
        data,
        input.format,
      );
      const model = await plugin.builders.structure.createModel(trajectory);
      const rootStructure = await plugin.builders.structure.createStructure(model);
      const structure =
        await plugin.builders.structure.insertStructureProperties(rootStructure);
      const components: ViewerComponent[] = [];
      if (input.isCoarse) {
        components.push({ type: "rna", selector: structure });
      } else {
        const rna = await plugin.builders.structure.tryCreateComponentFromExpression(
          structure,
          RNA_EXPRESSION,
          "rnagrainy-rna",
          { label: "RNA" },
        );
        const other = await plugin.builders.structure.tryCreateComponentFromExpression(
          structure,
          OTHER_POLYMER_EXPRESSION,
          "rnagrainy-other-polymer",
          { label: "Other polymers" },
        );
        if (rna) components.push({ type: "rna", selector: rna });
        if (other) components.push({ type: "other-polymer", selector: other });
      }

      const nonPolymerSource =
        !input.isCoarse && components.length > 0
          ? await plugin.builders.structure.tryCreateComponentFromExpression(
              structure,
              NON_POLYMER_EXPRESSION,
              "rnagrainy-non-polymer",
              { label: "Non-polymer" },
            )
          : undefined;

      if (!components.length)
        components.push({ type: "other-polymer", selector: structure });

      if (nonPolymerSource) {
        for (const type of NON_POLYMER_TYPES) {
          const selector = await plugin.builders.structure.tryCreateComponentStatic(
            nonPolymerSource,
            type,
          );

          if (selector) {
            components.push({
              type,
              selector,
            });
          }
        }

        const unknown =
          await plugin.builders.structure.tryCreateComponentFromExpression(
            nonPolymerSource,
            UNKNOWN_EXPRESSION,
            "rnagrainy-unknown",
            { label: "Unknown" },
          );

        if (unknown) {
          components.push({
            type: "unknown",
            selector: unknown,
          });
        }
      }

      entries.set(input.id, {
        dataRef: data.ref,
        components,
        representationType: "ball-and-stick",
        colorMode: "uniform",
        color: input.color,
        isCoarse: input.isCoarse,
        visible: visibility.get(input.id) ?? true,
      });
      await updateRepresentation(input.id, "ball-and-stick", "uniform");
    } catch (error) {
      entries.delete(input.id);
      await plugin.build().delete(data).commit();
      throw error;
    }
  };

  const failedStructures: StructureId[] = [];
  const errors: unknown[] = [];
  for (const input of structures) {
    try {
      await loadStructure(input);
    } catch (error) {
      failedStructures.push(input.id);
      errors.push(error);
    }
  }

  if (entries.size === 0) {
    plugin.dispose();
    throw new AggregateError(errors, "None of the structures could be loaded.");
  }

  return {
    failedStructures,
    hasNonPolymer: [...entries.values()].some((entry) =>
      entry.components.some(isNonPolymer),
    ),
    async replaceStructure(input) {
      const previous = entries.get(input.id);
      const canvas = plugin.canvas3d;
      const camera = canvas?.camera.getSnapshot();
      const manualReset = canvas?.props.camera.manualReset ?? false;
      canvas?.setProps({ camera: { manualReset: true } });
      try {
        await loadStructure(input);
        if (previous) {
          const entry = getEntry(input.id);
          entry.visible = visibility.get(input.id) ?? previous.visible;
          if (
            entry.representationType !== previous.representationType ||
            entry.colorMode !== previous.colorMode
          )
            await updateRepresentation(
              input.id,
              previous.representationType,
              previous.colorMode,
            );
          else applyVisibility(entry);
          await plugin.build().delete(previous.dataRef).commit();
        }
        canvas?.commit(true);
        if (camera) canvas?.requestCameraReset({ snapshot: camera, durationMs: 0 });
      } catch (error) {
        const replacement = entries.get(input.id);
        if (replacement && replacement.dataRef !== previous?.dataRef)
          await plugin.build().delete(replacement.dataRef).commit();
        if (previous) entries.set(input.id, previous);
        throw error;
      } finally {
        canvas?.setProps({ camera: { manualReset } });
      }
    },
    setNonPolymerVisibility(visible) {
      nonPolymerVisible = visible;
      entries.forEach(applyVisibility);
    },
    setVisibility(id, visible) {
      visibility.set(id, visible);
      const entry = entries.get(id);
      if (entry) {
        entry.visible = visible;
        applyVisibility(entry);
      }
    },
    async setRepresentation(id, type) {
      const entry = getEntry(id);
      if (entry.representationType !== type) {
        await updateRepresentation(id, type, entry.colorMode);
      }
    },
    async setColorMode(id, colorMode) {
      const entry = getEntry(id);
      if (entry.colorMode !== colorMode) {
        await updateRepresentation(id, entry.representationType, colorMode);
      }
    },
    dispose() {
      entries.clear();
      visibility.clear();
      plugin.dispose();
    },
  };
}

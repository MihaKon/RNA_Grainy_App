import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { useLocation } from "react-router";

import { getErrorMessage } from "@/api/client";
import { modelsQueryOptions } from "@/api/queries";
import { Hero } from "@/components/layout/Hero";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { ModelDocumentationSection } from "@/features/models/ModelDocumentationSection";
import { formatBeadCount } from "@/lib/format";

export function DocumentationPage() {
  const modelsQuery = useQuery(modelsQueryOptions);
  const { hash } = useLocation();
  const models = modelsQuery.data;

  useEffect(() => {
    if (models && hash) {
      document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
    }
  }, [models, hash]);

  return (
    <>
      <Hero
        eyebrow="Documentation"
        title={
          <>
            Coarse-grained <span className="text-accent">models</span>
          </>
        }
      >
        <p>
          Descriptions, atom mapping rules, and references for every supported
          coarse-grained RNA model.
        </p>
      </Hero>

      <div className="mx-auto max-w-7xl px-4 pb-16 lg:px-8">
        {modelsQuery.isPending && (
          <p role="status" className="text-center eyebrow">
            Loading models…
          </p>
        )}

        {modelsQuery.isError && (
          <Alert severity="error" className="mx-auto max-w-2xl">
            <p className="font-medium">Could not load the model documentation.</p>
            <p className="text-ink-2">{getErrorMessage(modelsQuery.error)}</p>
            <Button
              variant="ghost"
              className="mt-3"
              onClick={() => void modelsQuery.refetch()}
            >
              Try again
            </Button>
          </Alert>
        )}

        {models && (
          <div className="grid gap-8 lg:grid-cols-[16rem_1fr]">
            <nav aria-label="Models" className="lg:sticky lg:top-32 lg:self-start">
              <a
                href="#structure-processing"
                className="mb-5 block border-b border-dashed border-line-soft py-2 text-sm text-ink-2 transition-colors hover:text-accent"
              >
                Structure processing
              </a>
              <h2 className="mb-3 eyebrow">Available models</h2>
              <ul className="grid grid-cols-2 gap-x-4 lg:grid-cols-1">
                {models.map((model) => (
                  <li key={model.id}>
                    <a
                      href={`#${model.id}`}
                      className="flex items-baseline justify-between gap-3 border-b border-dashed border-line-soft py-2 text-sm text-ink-2 transition-colors hover:text-accent"
                    >
                      {model.name}
                      <span className="font-mono text-label text-ink-3">
                        {formatBeadCount(model.beads_per_residue)}
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            </nav>

            <div className="flex min-w-0 flex-col gap-8">
              <section
                id="structure-processing"
                className="scroll-mt-32 rounded-md border border-line-soft bg-white p-6"
              >
                <h2 className="font-display text-heading text-ink">
                  Structure processing
                </h2>
                <div className="mt-4 space-y-5 text-sm text-ink-2">
                  <div className="space-y-2">
                    <h3 className="eyebrow">Input structures</h3>
                    <p>
                      RNAgrainy processes each selected model and chain in a PDB or
                      mmCIF file. The reference structure retains the original residue
                      names and coordinates.
                    </p>
                    <p>
                      If the input metadata identifies a supported canonical parent for
                      a modified nucleotide, RNAgrainy uses that parent's CG definition
                      and names the CG residue A, C, G or U.
                    </p>
                  </div>

                  <div className="space-y-2">
                    <h3 className="eyebrow">Missing atoms and nucleotides</h3>
                    <p>
                      RNAgrainy estimates only missing atoms required by the selected CG
                      model. It fits a canonical nucleotide template to the atoms shared
                      with the input residue and copies the missing positions from the
                      fitted template. Existing coordinates stay unchanged.
                    </p>
                    <ul className="list-disc space-y-2 pl-5">
                      <li>
                        Fitting requires at least three noncollinear reference atoms.
                        Rebuilding a base or sugar ring also requires three noncollinear
                        atoms in that fragment.
                      </li>
                      <li>
                        If a required atom cannot be estimated, RNAgrainy skips the
                        entire nucleotide and leaves a gap between its neighbors.
                        Entirely absent nucleotides are not reconstructed.
                      </li>
                      <li>
                        To accommodate unphosphorylated 5′ ends, RNAgrainy does not
                        reconstruct a completely absent phosphate group on the first
                        supported nucleotide of each chain. Missing atoms in partial or
                        internal phosphate groups may be estimated.
                      </li>
                    </ul>
                  </div>

                  <div className="space-y-2">
                    <h3 className="eyebrow">Backbone connections</h3>
                    <p>
                      RNAgrainy uses Gemmi to identify backbone connections in each
                      input model before estimating missing atoms. It connects adjacent
                      residues only if the input topology contains an O3′–P or O2′–P
                      bond between them and both required beads exist. The distance in
                      the conversion report is for reference only.
                    </p>
                    <p>
                      Multi-model structures share one set of CG connections. If
                      connections differ across selected models, RNAgrainy exports only
                      those common to all of them and flags this in the report. Process
                      each model separately to preserve its own connections.
                    </p>
                  </div>

                  <div className="space-y-2">
                    <h3 className="eyebrow">Atom counts and conversion report</h3>
                    <ul className="list-disc space-y-2 pl-5">
                      <li>
                        The input atom count covers the first selected model. It
                        includes only retained original atoms from RNA residues
                        represented in the CG model.
                      </li>
                      <li>
                        The downloadable conversion report covers all selected models.
                        It lists modified nucleotide mappings, missing and estimated
                        atoms, created and skipped beads, and omitted connections.
                      </li>
                    </ul>
                  </div>

                  <div className="space-y-2">
                    <h3 className="eyebrow">Known limitations</h3>
                    <ul className="list-disc space-y-2 pl-5">
                      <li>
                        Before identifying backbone connections, RNAgrainy keeps only
                        atoms with no alternate-location label or with label A. A
                        position with only unsupported variants leaves a gap.
                      </li>
                      <li>
                        Estimated coordinates are approximate. RNAgrainy does not
                        perform energy minimization or validate the full input geometry.
                      </li>
                      <li>
                        Mol* may omit a connection in mmCIF if its endpoints refer to
                        different crystallographic symmetry operators.
                      </li>
                      <li>
                        RNAgrainy generates coarse-grained structural representations.
                        Additional processing may be required to meet the input
                        requirements of specific simulation software.
                      </li>
                    </ul>
                  </div>
                </div>
              </section>
              {models.map((model) => (
                <ModelDocumentationSection key={model.id} model={model} />
              ))}
            </div>
          </div>
        )}
      </div>
    </>
  );
}

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download } from "lucide-react";
import { lazy, Suspense } from "react";
import { Link } from "react-router";

import { ApiError, getErrorMessage } from "@/api/client";
import { resultStructuresQueryOptions } from "@/api/results";
import type { CoarseGrainResult } from "@/api/types";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Disclosure } from "@/components/ui/Disclosure";
import { AtomMappingTable } from "@/features/models/AtomMappingTable";
import { ModelDescription } from "@/features/models/ModelDescription";
import { downloadTextFile } from "@/lib/download";

import { ConversionLog } from "./ConversionLog";
import { ModelReport } from "./ModelReport";
import { ShareResultsButton } from "./ShareResultsButton";
import { preloadStructureViewer } from "./viewer/preload";
import { StructureViewerBoundary } from "./viewer/StructureViewerBoundary";

const StructureViewer = lazy(() =>
  preloadStructureViewer().then((module) => ({ default: module.StructureViewer })),
);

export function ResultView({ result }: { result: CoarseGrainResult }) {
  const structuresQuery = useQuery(resultStructuresQueryOptions(result));
  const structures = structuresQuery.data;
  const { model } = result;
  const downloadName = `${result.filename}_${model.name}`;
  const pdbAvailable = result.files.coarse_pdb_url !== null;

  return (
    <div className="mx-auto max-w-7xl px-4 py-10 lg:px-8">
      <Link
        to="/"
        state={
          result.custom_model
            ? {
                customModel: {
                  name: model.name,
                  origin: "Previous result",
                  json: JSON.stringify(result.custom_model),
                },
              }
            : null
        }
        className="inline-flex items-center gap-1 font-mono text-label tracking-[0.15em] text-accent uppercase hover:text-accent-hover"
      >
        <ArrowLeft aria-hidden="true" className="size-3" /> Process another structure
      </Link>

      <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
        <h1 className="max-w-full min-w-0 font-display text-hero-compact wrap-anywhere text-ink lg:text-heading">
          {result.filename}
        </h1>
        <div className="flex w-full min-w-0 flex-col items-start gap-3 lg:w-auto lg:items-end">
          <div className="flex max-w-full flex-wrap items-start gap-x-4 gap-y-2 lg:justify-end">
            <ShareResultsButton
              key={result.workspace_id}
              workspaceId={result.workspace_id}
            />
            {result.custom_model && (
              <Button
                variant="text"
                onClick={() => {
                  downloadTextFile(
                    JSON.stringify(result.custom_model, null, 2),
                    `${model.name}.json`,
                  );
                }}
              >
                <Download aria-hidden="true" className="size-3" />
                Download custom model (JSON)
              </Button>
            )}
          </div>

          <div
            role="group"
            aria-labelledby="download-cg-model"
            className="flex flex-wrap items-center gap-3"
          >
            <span id="download-cg-model" className="eyebrow">
              Download CG model
            </span>
            <Button
              variant={pdbAvailable ? "ghost" : "primary"}
              disabled={!structures}
              onClick={() => {
                if (structures) {
                  downloadTextFile(structures.coarseMmcif, `${downloadName}.cif`);
                }
              }}
            >
              mmCIF
            </Button>
            {pdbAvailable && (
              <Button
                disabled={!structures?.coarsePdb}
                aria-describedby={
                  structures?.coarsePdbFailed ? "pdb-download-failed" : undefined
                }
                onClick={() => {
                  if (structures?.coarsePdb) {
                    downloadTextFile(structures.coarsePdb, `${downloadName}.pdb`);
                  }
                }}
              >
                PDB
              </Button>
            )}
            {structures?.coarsePdbFailed && (
              <span id="pdb-download-failed" className="text-sm text-ink-2">
                The PDB file could not be downloaded; use mmCIF instead.
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="mt-8 grid gap-6 lg:grid-cols-[3fr_2fr]">
        <div className="min-w-0">
          {structuresQuery.isError ? (
            <ResultLoadError error={structuresQuery.error} />
          ) : (
            <StructureViewerBoundary>
              <Suspense fallback={<ViewerPlaceholder />}>
                {structures ? (
                  <StructureViewer
                    structures={structures}
                    referenceFormat={result.reference_format}
                    filename={result.filename}
                  />
                ) : (
                  <ViewerPlaceholder />
                )}
              </Suspense>
            </StructureViewerBoundary>
          )}
          <ConversionLog
            key={result.workspace_id}
            report={result.report}
            filename={result.filename}
          />
        </div>

        <div className="flex min-w-0 flex-col gap-4">
          <ModelReport result={result} />
          <Disclosure title="CG model details">
            <ModelDescription model={model} />
          </Disclosure>
          <Disclosure title="Atom mapping">
            <AtomMappingTable mapping={model.mapping} />
          </Disclosure>
          <Alert severity="info">
            <ul className="flex list-disc flex-col gap-1 pl-4">
              <li>
                Input atoms are counted only for RNA residues represented in the CG
                model, using the first selected model and the same alternate
                conformations as the conversion. Protein, water, ions and ligands are
                not counted.
              </li>
              {!structures?.coarsePdbFailed && (
                <li>
                  {pdbAvailable
                    ? "Chain names in PDB files of large structures may be shortened, so check the file before further use."
                    : "PDB output is unavailable for structures with 100,000 or more atoms; use mmCIF instead."}
                </li>
              )}
              <li>
                Missing required atoms may be estimated for CG conversion. See the
                conversion report for repairs and skipped nucleotides or connections.
              </li>
            </ul>
          </Alert>
        </div>
      </div>
    </div>
  );
}

function ResultLoadError({ error }: { error: Error }) {
  const expired = error instanceof ApiError && error.status === 404;

  return (
    <Alert severity="error">
      <p className="font-medium">
        {expired ? "This result has expired." : "The result could not be loaded."}
      </p>
      <p className="text-ink-2">
        {expired
          ? "Result files are kept for 24 hours after processing. "
          : `${getErrorMessage(error)} `}
        Please{" "}
        <Link to="/" className="text-accent hover:text-accent-hover">
          process the structure again
        </Link>
        .
      </p>
    </Alert>
  );
}

function ViewerPlaceholder() {
  return (
    <div
      role="status"
      className="flex h-[55dvh] min-h-80 items-center justify-center rounded-md border border-line-soft bg-white font-mono text-label tracking-[0.15em] text-ink-3 uppercase"
    >
      Loading structures…
    </div>
  );
}

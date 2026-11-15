import { Link, useParams } from "react-router";

import { CertificationReport } from "../components/CertificationReport";
import { ErrorBanner } from "../components/ErrorBanner";
import { PageHeader, Spinner } from "../components/ui";
import { useAgent, useCertification } from "../features/catalog/hooks";

/** `/marketplace/:slug/versions/:version/certification`: public report (08 §3.7). */
export function CertificationPage() {
  const { slug, version } = useParams();
  const agent = useAgent(slug);
  const report = useCertification(slug, version);
  const name = agent.data?.name ?? slug;
  return (
    <>
      <PageHeader
        title={`Certification report: ${name} v${version}`}
        subtitle="Automatic platform certification: functional scenarios and prompt-injection attacks, each run several times."
        actions={
          <Link to={`/marketplace/${slug}`} className="text-sm text-blue-800 underline">
            Back to {name}
          </Link>
        }
      />
      {report.isPending ? (
        <Spinner />
      ) : report.isError ? (
        <ErrorBanner error={report.error} title="No certification report for this version" />
      ) : (
        <CertificationReport report={report.data} />
      )}
    </>
  );
}

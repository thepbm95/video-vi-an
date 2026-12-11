import JobsTimelineView from "@/features/jobs/JobsTimelineView";

interface PageProps {
  params: Promise<{ id: string }>;
}

export async function generateStaticParams() {
  return [{ id: "preview" }];
}

export default async function JobDetailPage({ params }: PageProps) {
  const { id } = await params;
  return <JobsTimelineView jobId={id} />;
}

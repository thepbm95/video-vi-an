import SourceDetailView from "@/features/sources/SourceDetailView";

interface PageProps {
  params: Promise<{ id: string }>;
}

export async function generateStaticParams() {
  return [{ id: "preview" }];
}

export default async function SourceDetailPage({ params }: PageProps) {
  const { id } = await params;
  return <SourceDetailView sourceId={id} />;
}

import { Link } from "react-router-dom";

export default function ArchivedLink({ section }: { section: string }) {
  return (
    <Link to={`/archived/${section}`} className="btn btn-secondary btn-sm">
      Archived
    </Link>
  );
}

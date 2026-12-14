import { Link } from "react-router"

import { EmptyState } from "@/components/states"

export function NotFoundPage() {
  return (
    <div className="space-y-4">
      <EmptyState title="Page not found" hint="This address does not exist in the dashboard." />
      <p className="text-center text-sm">
        <Link to="/" className="text-primary hover:underline">
          Go to the overview
        </Link>
      </p>
    </div>
  )
}

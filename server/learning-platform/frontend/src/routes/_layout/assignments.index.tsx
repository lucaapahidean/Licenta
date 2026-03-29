import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { AlertCircle, CheckCircle, Clock } from "lucide-react"
import { OpenAPI } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import useAuth from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout/assignments/")({
  component: Assignments,
})

async function fetchAssignments() {
  const res = await fetch(`${OpenAPI.BASE}/api/v1/assignments/`, {
    headers: {
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
    },
  })
  if (!res.ok) throw new Error("Failed to fetch assignments")
  return res.json()
}

function statusBadge(status: string) {
  const map: Record<string, { variant: any; label: string }> = {
    draft: { variant: "outline", label: "Draft" },
    published: { variant: "default", label: "Active" },
    closed: { variant: "secondary", label: "Closed" },
    archived: { variant: "secondary", label: "Archived" },
  }
  const s = map[status] || { variant: "outline", label: status }
  return <Badge variant={s.variant}>{s.label}</Badge>
}

function deadlineText(deadline: string | null) {
  if (!deadline) return null
  const d = new Date(deadline)
  const now = new Date()
  const diff = d.getTime() - now.getTime()
  const hours = Math.floor(diff / (1000 * 60 * 60))
  const days = Math.floor(hours / 24)

  if (diff < 0) {
    return (
      <span className="text-destructive text-xs flex items-center gap-1">
        <AlertCircle className="h-3 w-3" />
        Deadline passed
      </span>
    )
  }
  if (hours < 24) {
    return (
      <span className="text-orange-500 text-xs flex items-center gap-1">
        <Clock className="h-3 w-3" />
        {hours}h remaining
      </span>
    )
  }
  return (
    <span className="text-muted-foreground text-xs flex items-center gap-1">
      <Clock className="h-3 w-3" />
      {days}d remaining
    </span>
  )
}

function Assignments() {
  const { user } = useAuth()
  const { data, isLoading } = useQuery({
    queryKey: ["assignments"],
    queryFn: fetchAssignments,
  })

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Assignments</h1>
        <p className="text-muted-foreground">
          {user?.role === "student"
            ? "Your active assignments across all courses."
            : "All assignments in your courses."}
        </p>
      </div>

      {isLoading ? (
        <div className="grid gap-4 md:grid-cols-2">
          {[1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-36 rounded-xl" />
          ))}
        </div>
      ) : data?.data?.length === 0 ? (
        <div className="text-center py-12 text-muted-foreground">
          No assignments available.
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {data?.data?.map((a: any) => (
            <Link
              key={a.id}
              to="/assignments/$assignmentId"
              params={{ assignmentId: a.id }}
            >
              <Card className="hover:border-primary/50 transition-colors cursor-pointer">
                <CardHeader className="pb-3">
                  <div className="flex items-center justify-between">
                    {statusBadge(a.status)}
                    {deadlineText(a.deadline)}
                  </div>
                  <CardTitle className="text-lg mt-2">{a.title}</CardTitle>
                  <CardDescription>
                    {a.evaluation_uploaded ? (
                      <>
                        {a.max_points} points
                        <span className="ml-2 inline-flex items-center gap-1 text-green-600">
                          <CheckCircle className="h-3 w-3" /> Auto-graded
                        </span>
                      </>
                    ) : (
                      <span className="text-muted-foreground">
                        No evaluation uploaded
                      </span>
                    )}
                  </CardDescription>
                </CardHeader>
                {a.description && (
                  <CardContent>
                    <p className="text-sm text-muted-foreground line-clamp-2">
                      {a.description}
                    </p>
                  </CardContent>
                )}
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

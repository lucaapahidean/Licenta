import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { AlertCircle, CheckCircle, Clock } from "lucide-react"
import { OpenAPI } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

export const Route = createFileRoute("/_layout/assignments/")({
  component: Assignments,
})

const api = (path: string) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    headers: {
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
    },
  }).then(async (r) => {
    if (!r.ok) throw new Error("Request failed")
    return r.json()
  })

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

function DeadlineCell({
  deadline,
  status,
}: {
  deadline: string | null
  status: string
}) {
  if (!deadline) {
    return <span className="text-sm text-muted-foreground">No deadline</span>
  }
  const d = new Date(deadline)
  const diff = d.getTime() - Date.now()
  const hours = Math.floor(diff / (1000 * 60 * 60))
  const days = Math.floor(hours / 24)

  // A closed/archived assignment can no longer be submitted to, so its deadline
  // is history — never flag it as overdue or count down to it.
  const finished = status === "closed" || status === "archived"

  let hint: React.ReactNode = null
  if (finished) {
    hint = null
  } else if (diff < 0) {
    hint = (
      <span className="flex items-center gap-1 text-xs text-destructive">
        <AlertCircle className="h-3 w-3" />
        Overdue
      </span>
    )
  } else if (hours < 24) {
    hint = (
      <span className="flex items-center gap-1 text-xs text-orange-500">
        <Clock className="h-3 w-3" />
        {hours}h left
      </span>
    )
  } else {
    hint = (
      <span className="flex items-center gap-1 text-xs text-muted-foreground">
        <Clock className="h-3 w-3" />
        {days}d left
      </span>
    )
  }

  return (
    <div className="flex flex-col">
      <span className={`text-sm ${finished ? "text-muted-foreground" : ""}`}>
        {d.toLocaleDateString("en-US", {
          month: "short",
          day: "numeric",
          year: "numeric",
        })}
      </span>
      {hint}
    </div>
  )
}

function Assignments() {
  const { data, isLoading } = useQuery({
    queryKey: ["assignments"],
    queryFn: () => api("/api/v1/assignments/"),
  })
  const { data: courses } = useQuery({
    queryKey: ["courses"],
    queryFn: () => api("/api/v1/courses/"),
  })

  const courseMap = new Map<string, any>(
    (courses?.data ?? []).map((c: any) => [c.id, c]),
  )

  // Sort by deadline, soonest first; assignments without a deadline sink to
  // the bottom of the list.
  const rows = [...(data?.data ?? [])].sort((a: any, b: any) => {
    if (a.deadline && b.deadline)
      return new Date(a.deadline).getTime() - new Date(b.deadline).getTime()
    if (a.deadline) return -1
    if (b.deadline) return 1
    return 0
  })

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Assignments</h1>
        <p className="text-muted-foreground">
          Every assignment across your courses, sorted by deadline.
        </p>
      </div>

      {isLoading ? (
        <Skeleton className="h-72 w-full rounded-xl" />
      ) : rows.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          No assignments available.
        </div>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Assignment</TableHead>
              <TableHead>Course</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Deadline</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((a: any) => {
              const course = courseMap.get(a.course_id)
              return (
                <TableRow key={a.id} className="hover:bg-muted/50">
                  <TableCell>
                    <Link
                      to="/assignments/$assignmentId"
                      params={{ assignmentId: a.id }}
                      className="font-medium hover:underline"
                    >
                      {a.title}
                    </Link>
                    {a.evaluation_uploaded && (
                      <span className="mt-0.5 flex items-center gap-1 text-xs text-green-600">
                        <CheckCircle className="h-3 w-3" />
                        {a.max_points} pts · Auto-graded
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    {course ? (
                      <Link
                        to="/courses/$courseId"
                        params={{ courseId: a.course_id }}
                        className="text-sm text-muted-foreground hover:text-foreground hover:underline"
                      >
                        {course.code}
                      </Link>
                    ) : (
                      <span className="text-sm text-muted-foreground">—</span>
                    )}
                  </TableCell>
                  <TableCell>{statusBadge(a.status)}</TableCell>
                  <TableCell>
                    <DeadlineCell deadline={a.deadline} status={a.status} />
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      )}
    </div>
  )
}

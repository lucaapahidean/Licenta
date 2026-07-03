import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { Bell, BookOpen, ClipboardList, Clock, FileCheck } from "lucide-react"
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

export const Route = createFileRoute("/_layout/")({
  component: Dashboard,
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

function StatCard({
  title,
  value,
  icon: Icon,
}: {
  title: string
  value: string | number
  icon: React.FC<React.SVGProps<SVGSVGElement>>
}) {
  return (
    <Card className="h-full transition-colors hover:border-primary/50">
      <CardHeader className="flex flex-row items-center justify-between pb-2">
        <CardTitle className="text-sm font-medium text-muted-foreground">
          {title}
        </CardTitle>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold">{value}</div>
      </CardContent>
    </Card>
  )
}

function relativeDeadline(deadline: string): {
  label: string
  urgent: boolean
} {
  const diff = new Date(deadline).getTime() - Date.now()
  const hours = Math.floor(diff / (1000 * 60 * 60))
  const days = Math.floor(hours / 24)
  if (hours < 24) return { label: `${Math.max(hours, 0)}h left`, urgent: true }
  return { label: `${days}d left`, urgent: false }
}

function submissionStatusBadge(status: string) {
  const map: Record<string, { variant: any; label: string }> = {
    completed: { variant: "default", label: "Completed" },
    running: { variant: "secondary", label: "Running" },
    pending: { variant: "secondary", label: "Pending" },
    failed: { variant: "destructive", label: "Failed" },
  }
  const s = map[status] || { variant: "outline", label: status }
  return (
    <Badge variant={s.variant} className="text-xs">
      {s.label}
    </Badge>
  )
}

function NotificationItem({ n }: { n: any }) {
  const body = (
    <div className="flex items-start gap-2">
      {!n.is_read && (
        <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-blue-500" />
      )}
      <div className={`flex flex-col ${n.is_read ? "pl-4" : ""}`}>
        <span className="text-sm font-medium">{n.title}</span>
        <span className="line-clamp-2 text-xs text-muted-foreground">
          {n.message}
        </span>
      </div>
    </div>
  )
  return n.related_url ? (
    <a
      href={n.related_url}
      className="rounded-lg border p-3 transition-colors hover:border-primary/50"
    >
      {body}
    </a>
  ) : (
    <div className="rounded-lg border p-3">{body}</div>
  )
}

function Dashboard() {
  const { user: currentUser } = useAuth()
  const isStudent = currentUser?.role === "student"
  const isProfOrAdmin =
    currentUser?.role === "professor" || currentUser?.role === "admin"

  const { data: courses } = useQuery({
    queryKey: ["courses"],
    queryFn: () => api("/api/v1/courses/"),
  })
  const { data: assignments } = useQuery({
    queryKey: ["assignments"],
    queryFn: () => api("/api/v1/assignments/"),
  })
  // Same query key/URL as the header NotificationBell so the two share one
  // fetch and stay in sync; we just show the first few here.
  const { data: notifications } = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api("/api/v1/notifications/?limit=20"),
    refetchInterval: 30000,
  })
  const { data: recentSubs } = useQuery({
    queryKey: ["dashboard-submissions"],
    queryFn: () => api("/api/v1/submissions/detailed/?limit=5"),
    enabled: isProfOrAdmin,
  })

  const coursesCount = courses?.count ?? "—"
  const assignmentsCount = assignments?.count ?? "—"
  const unreadCount = notifications?.unread_count ?? 0

  // id → course, so we can label assignments/submissions with their course.
  const courseMap = new Map<string, any>(
    (courses?.data ?? []).map((c: any) => [c.id, c]),
  )
  const assignmentMap = new Map<string, any>(
    (assignments?.data ?? []).map((a: any) => [a.id, a]),
  )

  // Students: their next few deadlines across all courses.
  const upcoming = (assignments?.data ?? [])
    .filter(
      (a: any) =>
        a.status === "published" &&
        a.deadline &&
        new Date(a.deadline).getTime() > Date.now(),
    )
    .sort(
      (a: any, b: any) =>
        new Date(a.deadline).getTime() - new Date(b.deadline).getTime(),
    )
    .slice(0, 5)

  const notifList = (notifications?.data ?? []).slice(0, 5)
  const subsList = recentSubs ?? []

  return (
    <div className="flex flex-col gap-8">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">
          Welcome back, {currentUser?.full_name || currentUser?.email}
        </h1>
        <p className="text-muted-foreground">
          {currentUser?.role === "professor"
            ? "Manage your courses and review student submissions."
            : currentUser?.role === "admin"
              ? "Monitor the system and manage users."
              : "View your courses and work on assignments."}
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <Link to="/courses">
          <StatCard title="Courses" value={coursesCount} icon={BookOpen} />
        </Link>
        <Link to="/assignments">
          <StatCard
            title="Assignments"
            value={assignmentsCount}
            icon={ClipboardList}
          />
        </Link>
        <Link to="/assignments">
          <StatCard
            title="Unread notifications"
            value={unreadCount}
            icon={Bell}
          />
        </Link>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Primary column: role-specific work list */}
        {isStudent ? (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-lg">
                <Clock className="h-4 w-4" />
                Upcoming deadlines
              </CardTitle>
              <CardDescription>
                Published assignments due soonest, across all your courses.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              {upcoming.length === 0 ? (
                <p className="py-6 text-center text-sm text-muted-foreground">
                  No upcoming deadlines. You're all caught up.
                </p>
              ) : (
                upcoming.map((a: any) => {
                  const rel = relativeDeadline(a.deadline)
                  const course = courseMap.get(a.course_id)
                  return (
                    <Link
                      key={a.id}
                      to="/assignments/$assignmentId"
                      params={{ assignmentId: a.id }}
                      className="flex items-center justify-between gap-3 rounded-lg border p-3 transition-colors hover:border-primary/50"
                    >
                      <div className="flex min-w-0 flex-col">
                        <span className="truncate text-sm font-medium">
                          {a.title}
                        </span>
                        {course && (
                          <span className="truncate text-xs text-muted-foreground">
                            {course.code} &middot; {course.name}
                          </span>
                        )}
                      </div>
                      <span
                        className={`shrink-0 text-xs ${
                          rel.urgent
                            ? "text-orange-500"
                            : "text-muted-foreground"
                        }`}
                      >
                        {rel.label}
                      </span>
                    </Link>
                  )
                })
              )}
            </CardContent>
          </Card>
        ) : (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-lg">
                <FileCheck className="h-4 w-4" />
                Recent submissions
              </CardTitle>
              <CardDescription>
                Latest submissions across your assignments.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              {subsList.length === 0 ? (
                <p className="py-6 text-center text-sm text-muted-foreground">
                  No submissions yet.
                </p>
              ) : (
                subsList.map((s: any) => {
                  const a = assignmentMap.get(s.assignment_id)
                  return (
                    <Link
                      key={s.id}
                      to="/assignments/$assignmentId"
                      params={{ assignmentId: s.assignment_id }}
                      className="flex items-center justify-between gap-3 rounded-lg border p-3 transition-colors hover:border-primary/50"
                    >
                      <div className="flex min-w-0 flex-col">
                        <span className="truncate text-sm font-medium">
                          {s.student_name || s.student_email}
                        </span>
                        <span className="truncate text-xs text-muted-foreground">
                          {a?.title || "Assignment"}
                        </span>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {s.status === "completed" &&
                          s.earned_points != null && (
                            <span className="text-xs text-muted-foreground">
                              {s.earned_points}/{s.total_points}
                            </span>
                          )}
                        {submissionStatusBadge(s.status)}
                      </div>
                    </Link>
                  )
                })
              )}
            </CardContent>
          </Card>
        )}

        {/* Secondary column: recent notifications (all roles) */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-lg">
              <Bell className="h-4 w-4" />
              Recent notifications
            </CardTitle>
            <CardDescription>
              Your latest platform activity and alerts.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-2">
            {notifications === undefined ? (
              <Skeleton className="h-24 w-full" />
            ) : notifList.length === 0 ? (
              <p className="py-6 text-center text-sm text-muted-foreground">
                No notifications yet.
              </p>
            ) : (
              notifList.map((n: any) => <NotificationItem key={n.id} n={n} />)
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { ChevronLeft, ChevronRight, Clock } from "lucide-react"
import { useMemo, useState } from "react"
import { OpenAPI } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"

export const Route = createFileRoute("/_layout/calendar")({
  component: CalendarPage,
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

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

function dayKey(d: Date) {
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

function sameDay(a: Date, b: Date) {
  return dayKey(a) === dayKey(b)
}

// 42 days (6 weeks) starting from the Monday on/of the week containing the 1st.
function buildMonthGrid(monthStart: Date): Date[] {
  const first = new Date(monthStart.getFullYear(), monthStart.getMonth(), 1)
  const offset = (first.getDay() + 6) % 7 // 0 = Monday
  const start = new Date(first)
  start.setDate(first.getDate() - offset)
  return Array.from({ length: 42 }, (_, i) => {
    const d = new Date(start)
    d.setDate(start.getDate() + i)
    return d
  })
}

function relativeDeadline(deadline: string) {
  const diff = new Date(deadline).getTime() - Date.now()
  if (diff < 0) return { label: "Overdue", urgent: true }
  const hours = Math.floor(diff / (1000 * 60 * 60))
  const days = Math.floor(hours / 24)
  if (hours < 24) return { label: `${hours}h left`, urgent: true }
  return { label: `${days}d left`, urgent: false }
}

function CalendarPage() {
  const { data: assignments, isLoading } = useQuery({
    queryKey: ["assignments"],
    queryFn: () => api("/api/v1/assignments/"),
  })
  const { data: courses } = useQuery({
    queryKey: ["courses"],
    queryFn: () => api("/api/v1/courses/"),
  })

  const [cursor, setCursor] = useState(() => {
    const now = new Date()
    return new Date(now.getFullYear(), now.getMonth(), 1)
  })

  const courseMap = new Map<string, any>(
    (courses?.data ?? []).map((c: any) => [c.id, c]),
  )

  const events = (assignments?.data ?? []).filter((a: any) => a.deadline)

  // dayKey → assignments due that day
  const byDay = useMemo(() => {
    const map = new Map<string, any[]>()
    for (const a of events) {
      const key = dayKey(new Date(a.deadline))
      const arr = map.get(key) ?? []
      arr.push(a)
      map.set(key, arr)
    }
    return map
  }, [events])

  const grid = useMemo(() => buildMonthGrid(cursor), [cursor])
  const today = new Date()

  const upcoming = [...events]
    .filter((a: any) => {
      // Closed/archived assignments can't be submitted to, so they don't belong
      // in an "upcoming" (actionable) list even if their deadline is in future.
      const finished = a.status === "closed" || a.status === "archived"
      return !finished && new Date(a.deadline).getTime() >= Date.now()
    })
    .sort(
      (a: any, b: any) =>
        new Date(a.deadline).getTime() - new Date(b.deadline).getTime(),
    )
    .slice(0, 8)

  const monthLabel = cursor.toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
  })

  const goToday = () => {
    const now = new Date()
    setCursor(new Date(now.getFullYear(), now.getMonth(), 1))
  }
  const shiftMonth = (delta: number) =>
    setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + delta, 1))

  if (isLoading) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-10 w-64" />
        <Skeleton className="h-[480px] w-full rounded-xl" />
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Calendar</h1>
        <p className="text-muted-foreground">
          Assignment deadlines across all your courses.
        </p>
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 space-y-0">
          <CardTitle className="text-lg">{monthLabel}</CardTitle>
          <div className="flex items-center gap-1">
            <Button variant="outline" size="sm" onClick={goToday}>
              Today
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Previous month"
              onClick={() => shiftMonth(-1)}
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Next month"
              onClick={() => shiftMonth(1)}
            >
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-7 border-t border-l">
            {WEEKDAYS.map((w) => (
              <div
                key={w}
                className="border-r border-b bg-muted/40 px-2 py-1.5 text-center text-xs font-medium text-muted-foreground"
              >
                {w}
              </div>
            ))}
            {grid.map((day) => {
              const inMonth = day.getMonth() === cursor.getMonth()
              const isToday = sameDay(day, today)
              const dayEvents = byDay.get(dayKey(day)) ?? []
              return (
                <div
                  key={day.toISOString()}
                  className={`min-h-24 border-r border-b p-1.5 ${
                    inMonth ? "" : "bg-muted/20"
                  }`}
                >
                  <div className="mb-1 flex justify-end">
                    <span
                      className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-xs ${
                        isToday
                          ? "bg-primary font-semibold text-primary-foreground"
                          : inMonth
                            ? "text-foreground"
                            : "text-muted-foreground"
                      }`}
                    >
                      {day.getDate()}
                    </span>
                  </div>
                  <div className="flex flex-col gap-1">
                    {dayEvents.slice(0, 3).map((a: any) => {
                      const course = courseMap.get(a.course_id)
                      // Closed/archived assignments are done — show them muted,
                      // never in alarming "overdue" red.
                      const finished =
                        a.status === "closed" || a.status === "archived"
                      const overdue =
                        !finished && new Date(a.deadline).getTime() < Date.now()
                      return (
                        <Link
                          key={a.id}
                          to="/assignments/$assignmentId"
                          params={{ assignmentId: a.id }}
                          title={`${a.title}${course ? ` — ${course.code}` : ""}`}
                          className={`truncate rounded px-1.5 py-0.5 text-xs transition-colors ${
                            finished
                              ? "bg-muted text-muted-foreground hover:bg-muted/80"
                              : overdue
                                ? "bg-destructive/10 text-destructive hover:bg-destructive/20"
                                : "bg-primary/10 text-primary hover:bg-primary/20"
                          }`}
                        >
                          {a.title}
                        </Link>
                      )
                    })}
                    {dayEvents.length > 3 && (
                      <span className="px-1.5 text-xs text-muted-foreground">
                        +{dayEvents.length - 3} more
                      </span>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg">
            <Clock className="h-4 w-4" />
            Upcoming deadlines
          </CardTitle>
          <CardDescription>The next deadlines coming up.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          {upcoming.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">
              No upcoming deadlines.
            </p>
          ) : (
            upcoming.map((a: any) => {
              const course = courseMap.get(a.course_id)
              const rel = relativeDeadline(a.deadline)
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
                    <span className="truncate text-xs text-muted-foreground">
                      {course ? `${course.code} · ` : ""}
                      {new Date(a.deadline).toLocaleDateString("en-US", {
                        month: "short",
                        day: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  </div>
                  <span
                    className={`shrink-0 text-xs ${
                      rel.urgent ? "text-orange-500" : "text-muted-foreground"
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
    </div>
  )
}

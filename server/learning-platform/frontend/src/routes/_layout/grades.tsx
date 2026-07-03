import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { useState } from "react"
import { OpenAPI } from "@/client"
import { Badge } from "@/components/ui/badge"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import useAuth from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout/grades")({
  component: Grades,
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

function pct(value: number | null | undefined) {
  return value == null ? "—" : `${Math.round(value)}%`
}

function Grades() {
  const { user } = useAuth()
  const isStudent = user?.role === "student"

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">
          {isStudent ? "My Grades" : "Gradebook"}
        </h1>
        <p className="text-muted-foreground">
          {isStudent
            ? "Your best score on each auto-graded assignment, across all courses."
            : "Review scores per assignment across the courses you teach."}
        </p>
      </div>
      {isStudent ? <StudentGrades /> : <ProfessorGradebook />}
    </div>
  )
}

// ── Student: best score per assignment ────────────────────────

function StudentGrades() {
  const { data: assignments, isLoading: loadingA } = useQuery({
    queryKey: ["assignments"],
    queryFn: () => api("/api/v1/assignments/"),
  })
  const { data: submissions, isLoading: loadingS } = useQuery({
    queryKey: ["submissions", "all"],
    queryFn: () => api("/api/v1/submissions/?limit=200"),
  })
  const { data: courses } = useQuery({
    queryKey: ["courses"],
    queryFn: () => api("/api/v1/courses/"),
  })

  const courseMap = new Map<string, any>(
    (courses?.data ?? []).map((c: any) => [c.id, c]),
  )

  // Group the student's submissions by assignment.
  const byAssignment = new Map<string, any[]>()
  for (const s of submissions?.data ?? []) {
    const arr = byAssignment.get(s.assignment_id) ?? []
    arr.push(s)
    byAssignment.set(s.assignment_id, arr)
  }

  const rows = (assignments?.data ?? []).map((a: any) => {
    const subs = byAssignment.get(a.id) ?? []
    const scored = subs
      .filter((s: any) => s.status === "completed" && s.percentage != null)
      .map((s: any) => s.percentage as number)
    const best = scored.length ? Math.max(...scored) : null
    return { assignment: a, attempts: subs.length, best }
  })

  const gradedRows = rows.filter((r: any) => r.best != null)
  const average = gradedRows.length
    ? gradedRows.reduce((sum: number, r: any) => sum + r.best, 0) /
      gradedRows.length
    : null

  if (loadingA || loadingS) {
    return <Skeleton className="h-64 w-full rounded-xl" />
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-4 sm:grid-cols-3">
        <SummaryCard label="Average score" value={pct(average)} />
        <SummaryCard
          label="Graded assignments"
          value={`${gradedRows.length}`}
        />
        <SummaryCard label="Total assignments" value={`${rows.length}`} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Results</CardTitle>
          <CardDescription>
            Your best completed submission for each assignment.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {rows.length === 0 ? (
            <p className="py-8 text-center text-sm text-muted-foreground">
              No assignments yet.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Assignment</TableHead>
                  <TableHead>Course</TableHead>
                  <TableHead>Attempts</TableHead>
                  <TableHead className="text-right">Best score</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r: any) => {
                  const a = r.assignment
                  const course = courseMap.get(a.course_id)
                  return (
                    <TableRow key={a.id}>
                      <TableCell>
                        <Link
                          to="/assignments/$assignmentId"
                          params={{ assignmentId: a.id }}
                          className="font-medium hover:underline"
                        >
                          {a.title}
                        </Link>
                      </TableCell>
                      <TableCell className="text-sm text-muted-foreground">
                        {course ? course.code : "—"}
                      </TableCell>
                      <TableCell className="text-sm text-muted-foreground">
                        {r.attempts}
                      </TableCell>
                      <TableCell className="text-right">
                        {r.best != null ? (
                          <span className="font-medium">{pct(r.best)}</span>
                        ) : !a.evaluation_uploaded ? (
                          <Badge variant="outline">Not graded</Badge>
                        ) : r.attempts > 0 ? (
                          <Badge variant="secondary">Submitted</Badge>
                        ) : (
                          <span className="text-sm text-muted-foreground">
                            No submission
                          </span>
                        )}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

// ── Professor: per-assignment gradebook ───────────────────────

function ProfessorGradebook() {
  const { data: courses } = useQuery({
    queryKey: ["courses"],
    queryFn: () => api("/api/v1/courses/"),
  })
  const [courseId, setCourseId] = useState("")
  const [assignmentId, setAssignmentId] = useState("")

  const { data: assignments } = useQuery({
    queryKey: ["assignments", "course", courseId],
    queryFn: () => api(`/api/v1/assignments/?course_id=${courseId}`),
    enabled: !!courseId,
  })

  const { data: students, isLoading } = useQuery({
    queryKey: ["gradebook", assignmentId],
    queryFn: () => api(`/api/v1/review/assignments/${assignmentId}/students`),
    enabled: !!assignmentId,
  })

  const list = students ?? []
  const graded = list.filter((s: any) => s.best_percentage != null)
  const average = graded.length
    ? graded.reduce((sum: number, s: any) => sum + s.best_percentage, 0) /
      graded.length
    : null
  const submitted = list.filter((s: any) => s.submission_count > 0).length

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap gap-3">
        <Select
          value={courseId}
          onValueChange={(v) => {
            setCourseId(v)
            setAssignmentId("")
          }}
        >
          <SelectTrigger className="w-64">
            <SelectValue placeholder="Select course" />
          </SelectTrigger>
          <SelectContent>
            {(courses?.data ?? []).map((c: any) => (
              <SelectItem key={c.id} value={c.id}>
                {c.code} &middot; {c.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select
          value={assignmentId}
          onValueChange={setAssignmentId}
          disabled={!courseId}
        >
          <SelectTrigger className="w-64">
            <SelectValue placeholder="Select assignment" />
          </SelectTrigger>
          <SelectContent>
            {(assignments?.data ?? []).map((a: any) => (
              <SelectItem key={a.id} value={a.id}>
                {a.title}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {!assignmentId ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            Select a course and an assignment to see student scores.
          </CardContent>
        </Card>
      ) : isLoading ? (
        <Skeleton className="h-64 w-full rounded-xl" />
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <SummaryCard label="Class average" value={pct(average)} />
            <SummaryCard
              label="Submitted"
              value={`${submitted}/${list.length}`}
            />
            <SummaryCard label="Students" value={`${list.length}`} />
          </div>

          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Student scores</CardTitle>
              <CardDescription>
                Best score for every student the assignment is visible to.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {list.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted-foreground">
                  No students can see this assignment yet. Publish it to a group
                  first.
                </p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Student</TableHead>
                      <TableHead>Attempts</TableHead>
                      <TableHead className="text-right">Best score</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {list.map((s: any) => (
                      <TableRow key={s.student_id}>
                        <TableCell>
                          <div className="flex flex-col">
                            <span className="text-sm font-medium">
                              {s.student_name || s.student_email}
                            </span>
                            <span className="text-xs text-muted-foreground">
                              {s.student_email}
                            </span>
                          </div>
                        </TableCell>
                        <TableCell className="text-sm text-muted-foreground">
                          {s.submission_count}
                        </TableCell>
                        <TableCell className="text-right">
                          {s.best_percentage != null ? (
                            <span className="font-medium">
                              {pct(s.best_percentage)}
                            </span>
                          ) : s.submission_count > 0 ? (
                            <Badge variant="secondary">Submitted</Badge>
                          ) : (
                            <span className="text-sm text-muted-foreground">
                              No submission
                            </span>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  )
}

function SummaryCard({ label, value }: { label: string; value: string }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm font-medium text-muted-foreground">
          {label}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold">{value}</div>
      </CardContent>
    </Card>
  )
}

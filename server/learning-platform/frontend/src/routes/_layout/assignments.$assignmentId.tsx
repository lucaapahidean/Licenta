import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import {
  BookOpen,
  CheckCircle,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  Hammer,
  Loader2,
  Pencil,
  Play,
  Search,
  Send,
  ShieldCheck,
  Square,
  Trash2,
  Upload,
  UsersRound,
  XCircle,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { OpenAPI } from "@/client"
import { MossSection } from "@/components/Assignments/MossSection"
import { InfoTooltip } from "@/components/Common/InfoTooltip"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"

import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { useExamLock } from "@/hooks/useExamLock"
import { useSeb } from "@/hooks/useSeb"

export const Route = createFileRoute("/_layout/assignments/$assignmentId")({
  component: AssignmentDetail,
})

// ── API helpers ───────────────────────────────────────────────

const api = (path: string, opts?: RequestInit) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    ...opts,
    headers: {
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
      ...opts?.headers,
    },
  }).then(async (r) => {
    if (!r.ok) {
      const body = await r.json().catch(() => ({}))
      throw new Error(body.detail || `Request failed: ${r.status}`)
    }
    return r.json()
  })

const apiJson = (path: string, opts?: RequestInit) =>
  api(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...opts?.headers },
  })

// Download the assignment's .seb config file (authenticated request → blob →
// browser download). `starter` fetches the freshly generated starter (for the
// professor to load into the SEB Config Tool); the default fetches the file
// students launch with (the professor's uploaded config when present).
async function downloadSebFile(assignmentId: string, starter = false) {
  const r = await fetch(
    `${OpenAPI.BASE}/api/v1/assignments/${assignmentId}/seb-file${
      starter ? "?starter=true" : ""
    }`,
    {
      headers: {
        Authorization: `Bearer ${localStorage.getItem("access_token")}`,
      },
    },
  )
  if (!r.ok) {
    const body = await r.json().catch(() => ({}))
    throw new Error(body.detail || "Could not download SEB config")
  }
  const blob = await r.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = `assignment-${assignmentId}.seb`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

// ── Main component ────────────────────────────────────────────

function AssignmentDetail() {
  const { assignmentId } = Route.useParams()
  const { user } = useAuth()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const qc = useQueryClient()
  const navigate = useNavigate()

  const isStudent = user?.role === "student"
  const isProfessor = user?.role === "professor" || user?.role === "admin"

  const { isSeb } = useSeb()
  const { setLocked } = useExamLock()

  // ── Queries ───────────────────────────────────────────────

  const { data: assignment, isLoading } = useQuery({
    queryKey: ["assignment", assignmentId],
    queryFn: () => apiJson(`/api/v1/assignments/${assignmentId}`),
    // While a student is sitting this exam in SEB, poll so we notice the
    // professor closing it and can redirect them out to the SEB quit page.
    refetchInterval: (query) => {
      const a = query.state.data as any
      return isStudent && isSeb && a?.seb_required && a?.status === "published"
        ? 5000
        : false
    },
  })

  // The course this assignment belongs to — shown as a breadcrumb so it's clear
  // which course you're inside (an assignment is always reached under a course).
  const { data: course } = useQuery({
    queryKey: ["course", assignment?.course_id],
    queryFn: () => apiJson(`/api/v1/courses/${assignment.course_id}`),
    enabled: !!assignment?.course_id,
  })

  // A SEB-required assignment, opened as a student inside Safe Exam Browser, is
  // a live exam: lock the surrounding navigation so they can't leave it. The
  // gate (shown when not in SEB) stays unlocked so they can still get out and
  // download the SEB config.
  const sebRequired = !!assignment?.seb_required
  // The student has finished (locked themselves out of) this assignment.
  const finishedByMe = isStudent && !!assignment?.finished_by_me
  const examLocked = isStudent && sebRequired && isSeb
  useEffect(() => {
    setLocked(examLocked)
    return () => setLocked(false)
  }, [examLocked, setLocked])

  // Send SEB to its quit URL (which makes it quit / unlock the device) the
  // moment the exam is over for this student — the professor closed the
  // assignment, or the student already finished it (e.g. re-opened SEB after
  // finishing). The teardown already revoked the pod, exactly like a non-SEB
  // close; this just ends the locked session.
  useEffect(() => {
    if (examLocked && (assignment?.status === "closed" || finishedByMe)) {
      window.location.href = `${window.location.origin}/seb-quit`
    }
  }, [examLocked, assignment?.status, finishedByMe])

  // Finish the exam voluntarily: record the lock-out (no re-entry) and let the
  // backend capture + tear down the workspace (so the professor can review the
  // finished work, same as a normal close), then redirect to the SEB quit page
  // so SEB unlocks the device.
  const [finishing, setFinishing] = useState(false)
  const finishExam = async () => {
    setFinishing(true)
    try {
      const fd = new FormData()
      if (trackingInstanceId) fd.append("instance_id", trackingInstanceId)
      await api(`/api/v1/assignments/${assignmentId}/finish`, {
        method: "POST",
        body: fd,
      })
    } catch (e) {
      // Don't end the session if we couldn't lock the student out — otherwise
      // they could quit and re-enter.
      showErrorToast((e as Error).message)
      setFinishing(false)
      return
    }
    window.location.href = `${window.location.origin}/seb-quit`
  }

  // Student submissions (uses normal endpoint which sanitizes reports)
  const { data: submissions } = useQuery({
    queryKey: ["submissions", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/submissions/?assignment_id=${assignmentId}`),
    refetchInterval: 10000,
    enabled: isStudent,
  })

  // Professor submissions filter state
  const [studentFilter, setStudentFilter] = useState("")
  const [debouncedFilter, setDebouncedFilter] = useState("")
  // Filter the All Submissions table to a specific submission (vm id). Set when
  // the professor opens a submission for review.
  const [submissionIdFilter, setSubmissionIdFilter] = useState("")

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedFilter(studentFilter), 300)
    return () => clearTimeout(timer)
  }, [studentFilter])

  // Professor submissions (uses detailed endpoint with student info)
  const { data: profSubmissions } = useQuery({
    queryKey: ["submissions-detailed", assignmentId, debouncedFilter],
    queryFn: () => {
      const params = new URLSearchParams()
      params.set("assignment_id", assignmentId)
      if (debouncedFilter) params.set("student_name", debouncedFilter)
      return apiJson(`/api/v1/submissions/detailed/?${params.toString()}`)
    },
    refetchInterval: 10000,
    enabled: isProfessor,
  })

  // Professors may preview (try to solve) a draft assignment before publishing.
  const canPreview = isProfessor && assignment?.status === "draft"

  const { data: instances } = useQuery({
    queryKey: ["my-instances", assignmentId],
    queryFn: () =>
      api(`/api/v1/workspaces/instances?assignment_id=${assignmentId}`),
    // A SEB-locked assignment refuses to list instances outside SEB, so skip
    // the query (and its 403) until the student is actually in SEB. Finished
    // students are locked out, so don't query for them either.
    enabled:
      (isStudent && (!sebRequired || isSeb) && !finishedByMe) || canPreview,
  })

  // Groups that have visibility for this assignment (professor view)
  const { data: assignmentGroups } = useQuery({
    queryKey: ["assignment-groups", assignmentId],
    queryFn: () => apiJson(`/api/v1/assignments/${assignmentId}/groups`),
    enabled: isProfessor && !!assignment,
  })

  // ── Instance state ────────────────────────────────────────

  const [launchedInstanceId, setLaunchedInstanceId] = useState<string | null>(
    null,
  )
  // Preview-evaluation submission id (professor testing a draft pipeline).
  const [previewSubId, setPreviewSubId] = useState<string | null>(null)

  const existingInstance = instances?.find?.(
    (i: any) => i.status === "Running" || i.status === "Unhealthy/Starting",
  )

  const trackingInstanceId =
    launchedInstanceId || existingInstance?.instance_id || null

  const { data: instanceDetail } = useQuery({
    queryKey: ["instance-detail", trackingInstanceId],
    queryFn: () => api(`/api/v1/workspaces/instances/${trackingInstanceId}`),
    enabled: !!trackingInstanceId,
    refetchInterval: (query) => {
      const detail = query.state.data as any
      if (!detail) return 3000
      if (detail.pod_status === "Running") return false
      return 3000
    },
  })

  const isPodRunning = instanceDetail?.pod_status === "Running"

  const isOlder =
    instanceDetail?.created_at &&
    !instanceDetail.created_at.startsWith("0m") &&
    instanceDetail.created_at !== "Unknown"

  const { data: instanceLogs } = useQuery({
    queryKey: ["instance-logs", trackingInstanceId],
    queryFn: () =>
      api(`/api/v1/workspaces/instances/${trackingInstanceId}/logs?lines=50`),
    enabled: !!trackingInstanceId && isPodRunning && !isOlder,
    refetchInterval: (query) => {
      const data = query.state.data as any
      const text = typeof data === "string" ? data : JSON.stringify(data || {})
      return text.includes("Web UI available at") ? false : 2000
    },
  })

  const logsText =
    typeof instanceLogs === "string"
      ? instanceLogs
      : JSON.stringify(instanceLogs || {})

  // ── Delay Logic for Nginx Ingress ─────────────────────────
  const logsIndicateReady =
    isPodRunning && (isOlder || logsText.includes("Web UI available at"))
  const [instanceReady, setInstanceReady] = useState(false)

  useEffect(() => {
    if (logsIndicateReady && !instanceReady) {
      const delay = isOlder ? 0 : 3000
      const timer = setTimeout(() => {
        setInstanceReady(true)
      }, delay)
      return () => clearTimeout(timer)
    }
    if (!logsIndicateReady && instanceReady) {
      setInstanceReady(false)
    }
  }, [logsIndicateReady, instanceReady, isOlder])

  const instanceUrl = instanceDetail?.url || ""
  const hasInstance = !!trackingInstanceId
  const instanceWaiting = hasInstance && !instanceReady

  // ── Mutations ─────────────────────────────────────────────

  const launchMutation = useMutation({
    mutationFn: async () => {
      if (!assignment?.image_name)
        throw new Error("No workspace image configured")
      const fd = new FormData()
      fd.append("image_name", assignment.image_name)
      fd.append("assignment_id", assignmentId)
      return api("/api/v1/workspaces/instances", { method: "POST", body: fd })
    },
    onSuccess: (data) => {
      setLaunchedInstanceId(data.instance_id)
      setPreviewSubId(null)
      qc.invalidateQueries({ queryKey: ["my-instances"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const submitMutation = useMutation({
    mutationFn: async () => {
      if (!trackingInstanceId) throw new Error("No active workspace instance")
      const fd = new FormData()
      fd.append("assignment_id", assignmentId)
      fd.append("instance_id", trackingInstanceId)
      return api("/api/v1/submissions/", { method: "POST", body: fd })
    },
    onSuccess: () => {
      showSuccessToast("Submitted — evaluation is running")
      qc.invalidateQueries({ queryKey: ["submissions", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const stopMutation = useMutation({
    mutationFn: async () => {
      if (!trackingInstanceId) return
      return api(`/api/v1/workspaces/instances/${trackingInstanceId}`, {
        method: "DELETE",
      })
    },
    onSuccess: () => {
      setLaunchedInstanceId(null)
      setInstanceReady(false)
      setPreviewSubId(null)
      showSuccessToast("Workspace stopped")
      qc.invalidateQueries({ queryKey: ["my-instances"] })
      qc.invalidateQueries({ queryKey: ["instance-detail"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const closeMutation = useMutation({
    mutationFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/close`, {
        method: "POST",
      }),
    onSuccess: () => {
      showSuccessToast("Assignment closed")
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  // ── Preview evaluation (professor testing a draft) ────────
  const previewEvalMutation = useMutation({
    mutationFn: async () => {
      if (!trackingInstanceId)
        throw new Error("No preview workspace running")
      const fd = new FormData()
      fd.append("instance_id", trackingInstanceId)
      return api(`/api/v1/assignments/${assignmentId}/preview-eval`, {
        method: "POST",
        body: fd,
      })
    },
    onSuccess: (data: any) => setPreviewSubId(data.vm_submission_id),
    onError: (e: Error) => showErrorToast(e.message),
  })

  const { data: previewResult } = useQuery({
    queryKey: ["preview-eval", assignmentId, previewSubId],
    queryFn: () =>
      apiJson(
        `/api/v1/assignments/${assignmentId}/preview-eval/${previewSubId}`,
      ),
    enabled: !!previewSubId,
    refetchInterval: (query) => {
      const d = query.state.data as any
      return d?.status === "Completed" || d?.status === "Failed" ? false : 3000
    },
  })

  const refreshMutation = useMutation({
    mutationFn: (subId: string) =>
      apiJson(`/api/v1/submissions/${subId}/refresh`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["submissions", assignmentId] })
      qc.invalidateQueries({
        queryKey: ["submissions-detailed", assignmentId],
      })
    },
  })

  // ── Expanded submission detail state ──────────────────────
  const [expandedSubId, setExpandedSubId] = useState<string | null>(null)
  const [expandedReport, setExpandedReport] = useState<any>(null)
  const [loadingReport, setLoadingReport] = useState(false)

  const toggleExpand = async (subId: string, inlineReport?: any) => {
    if (expandedSubId === subId) {
      setExpandedSubId(null)
      setExpandedReport(null)
      return
    }
    setExpandedSubId(subId)
    if (inlineReport) {
      setExpandedReport(inlineReport)
      return
    }
    // Fetch from API
    setLoadingReport(true)
    try {
      const detail = await apiJson(`/api/v1/submissions/${subId}`)
      setExpandedReport(detail.report)
    } catch {
      setExpandedReport(null)
    } finally {
      setLoadingReport(false)
    }
  }

  // ── Publish dialog state ──────────────────────────────────
  const [publishOpen, setPublishOpen] = useState(false)

  // ── Loading ───────────────────────────────────────────────

  if (isLoading) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-[400px] w-full rounded-xl" />
      </div>
    )
  }

  if (!assignment) {
    return (
      <p className="py-12 text-center text-muted-foreground">
        Assignment not found.
      </p>
    )
  }

  const pointsText = assignment.evaluation_uploaded
    ? `${assignment.max_points} points`
    : null

  // Choose which submissions list to render
  const rawSubmissions = isProfessor ? profSubmissions : submissions?.data
  const displaySubmissions =
    isProfessor && submissionIdFilter
      ? (rawSubmissions ?? []).filter((s: any) =>
          (s.vm_submission_id || "")
            .toLowerCase()
            .includes(submissionIdFilter.toLowerCase()),
        )
      : rawSubmissions
  const displayCount = isProfessor
    ? (displaySubmissions?.length ?? 0)
    : (submissions?.count ?? 0)

  // ── Render ────────────────────────────────────────────────

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          {course && (
            <Link
              to="/courses/$courseId"
              params={{ courseId: assignment.course_id }}
              className="mb-1 inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span>
                {course.code} &middot; {course.name}
              </span>
            </Link>
          )}
          <h1 className="text-2xl font-bold tracking-tight">
            {assignment.title}
          </h1>
          <p className="text-muted-foreground mt-1">
            {pointsText && <span>{pointsText}</span>}
            {assignment.deadline && (
              <span className={pointsText ? "ml-3" : ""}>
                Due:{" "}
                {new Date(assignment.deadline).toLocaleDateString("en-US", {
                  year: "numeric",
                  month: "long",
                  day: "numeric",
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </span>
            )}
            {!pointsText && !assignment.deadline && (
              <span>No evaluation uploaded yet</span>
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge
            variant={
              assignment.status === "published" ? "default" : "secondary"
            }
          >
            {assignment.status}
          </Badge>
          {isProfessor && assignment.status === "draft" && (
            <Button size="sm" onClick={() => setPublishOpen(true)}>
              Publish
            </Button>
          )}
          {isProfessor && assignment.status === "draft" && (
            <DeleteAssignmentDialog
              assignmentId={assignmentId}
              title={assignment.title}
              onDeleted={() =>
                navigate({
                  to: "/courses/$courseId",
                  params: { courseId: assignment.course_id },
                })
              }
            />
          )}
          {isProfessor && assignment.status === "published" && (
            <LoadingButton
              size="sm"
              variant="outline"
              onClick={() => closeMutation.mutate()}
              loading={closeMutation.isPending}
            >
              Close
            </LoadingButton>
          )}
        </div>
      </div>

      {/* Publish dialog */}
      {isProfessor && (
        <PublishDialog
          assignmentId={assignmentId}
          courseId={assignment.course_id}
          open={publishOpen}
          onOpenChange={setPublishOpen}
        />
      )}

      {/* Description */}
      {assignment.description && (
        <Card>
          <CardContent className="pt-6 whitespace-pre-wrap">
            {assignment.description}
          </CardContent>
        </Card>
      )}

      {/* Professor: visible groups */}
      {isProfessor &&
        assignment.status !== "draft" &&
        assignmentGroups &&
        assignmentGroups.length > 0 && (
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-base flex items-center gap-2">
                <UsersRound className="h-4 w-4" /> Visible to Groups
              </CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-2">
                {assignmentGroups.map((ag: any) => (
                  <Badge key={ag.group_id} variant="secondary">
                    {ag.group_name}
                  </Badge>
                ))}
              </div>
            </CardContent>
          </Card>
        )}

      {/* Professor: Assignment Settings */}
      {isProfessor && (
        <AssignmentSettingsCard
          assignment={assignment}
          assignmentId={assignmentId}
        />
      )}

      {/* Professor: Evaluation Bundle Upload */}
      {isProfessor && (
        <EvalUploadCard assignment={assignment} assignmentId={assignmentId} />
      )}

      {/* Professor: MOSS Plagiarism Check */}
      {isProfessor && assignment.status !== "draft" && (
        <MossSection assignmentId={assignmentId} />
      )}

      {/* Professor: Submission Review (closed assignments) */}
      {isProfessor && assignment.status === "closed" && (
        <ReviewSection
          assignmentId={assignmentId}
          imageName={assignment.image_name}
          onFocusSubmission={(vmId) => setSubmissionIdFilter(vmId ?? "")}
        />
      )}

      {/* Professor: Preview workspace (draft assignments) */}
      {canPreview && (
        <Card>
          <CardHeader>
            <CardTitle className="text-lg">Preview Workspace</CardTitle>
            <CardDescription>
              Try solving this assignment yourself before publishing it. This
              launches the assignment's workspace image under the same internet
              and shared-directory settings students will get.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {!assignment.image_name ? (
              <p className="text-sm text-destructive">
                Set a workspace image in Assignment Settings to preview.
              </p>
            ) : (
              <>
                {instanceWaiting && (
                  <div className="flex flex-col items-center justify-center gap-4 py-12 rounded-lg border border-dashed">
                    <Loader2 className="h-8 w-8 animate-spin text-primary" />
                    <p className="text-sm text-muted-foreground">
                      Setting up your preview workspace…
                    </p>
                    <LoadingButton
                      variant="destructive"
                      size="sm"
                      onClick={() => stopMutation.mutate()}
                      loading={stopMutation.isPending}
                    >
                      <Square className="mr-2 h-3 w-3" />
                      Cancel
                    </LoadingButton>
                  </div>
                )}

                {!hasInstance && (
                  <LoadingButton
                    onClick={() => launchMutation.mutate()}
                    loading={launchMutation.isPending}
                  >
                    <Play className="mr-2 h-4 w-4" />
                    Launch Preview
                  </LoadingButton>
                )}

                {instanceReady && (
                  <>
                    <div className="flex items-center gap-3 flex-wrap">
                      {assignment.evaluation_uploaded && (
                        <LoadingButton
                          onClick={() => previewEvalMutation.mutate()}
                          loading={
                            previewEvalMutation.isPending ||
                            previewResult?.status === "Pending" ||
                            previewResult?.status === "Running"
                          }
                        >
                          <Send className="mr-2 h-4 w-4" />
                          Test Evaluation
                        </LoadingButton>
                      )}
                      <Button
                        variant="outline"
                        onClick={() => window.open(instanceUrl, "_blank")}
                      >
                        <ExternalLink className="mr-2 h-4 w-4" />
                        Open in New Tab
                      </Button>
                      <LoadingButton
                        variant="destructive"
                        size="sm"
                        onClick={() => stopMutation.mutate()}
                        loading={stopMutation.isPending}
                      >
                        <Square className="mr-2 h-3 w-3" />
                        Stop
                      </LoadingButton>
                    </div>

                    {previewSubId && (
                      <div className="rounded-lg border bg-muted/30 p-3">
                        <div className="flex items-center gap-2 text-sm font-medium">
                          Evaluation test
                          {previewResult ? (
                            <StatusBadge
                              status={(previewResult.status || "").toLowerCase()}
                            />
                          ) : (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          )}
                        </div>
                        {previewResult?.report ? (
                          <div className="mt-3">
                            <ReportDetails
                              report={previewResult.report}
                              isProfessor={true}
                            />
                          </div>
                        ) : (
                          <p className="mt-2 text-xs text-muted-foreground">
                            {previewResult?.status === "Failed"
                              ? "Evaluation failed — check the pipeline/bundle."
                              : "Running the evaluation pipeline on your preview workspace…"}
                          </p>
                        )}
                      </div>
                    )}

                    {instanceUrl && (
                      <div className="rounded-lg border overflow-hidden">
                        <iframe
                          src={instanceUrl}
                          className="w-full border-0"
                          style={{ height: "70vh" }}
                          allow="clipboard-read; clipboard-write"
                          title="Preview Workspace"
                        />
                      </div>
                    )}
                  </>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}

      {/* Student: finished this exam — locked out, can only review results */}
      {isStudent &&
        assignment.status === "published" &&
        finishedByMe && <ExamFinishedCard />}

      {/* Student: Safe Exam Browser gate (assignment requires SEB, but the
          student is not in SEB yet) */}
      {isStudent &&
        assignment.status === "published" &&
        sebRequired &&
        !isSeb &&
        !finishedByMe && (
          <SebGate assignmentId={assignmentId} title={assignment.title} />
        )}

      {/* Student: Workspace Area */}
      {isStudent &&
        assignment.status === "published" &&
        assignment.image_name &&
        !finishedByMe &&
        (!sebRequired || isSeb) && (
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Workspace</CardTitle>
              <CardDescription>
                {instanceReady
                  ? "Your development environment is running."
                  : instanceWaiting
                    ? "Your workspace is starting up..."
                    : "Launch the development environment to work on this assignment."}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              {instanceWaiting && (
                <div className="flex flex-col items-center justify-center gap-4 py-12 rounded-lg border border-dashed">
                  <Loader2 className="h-8 w-8 animate-spin text-primary" />
                  <div className="text-center">
                    <p className="text-sm font-medium">
                      Setting up your workspace
                    </p>
                    <p className="text-xs text-muted-foreground mt-1">
                      This usually takes 30–60 seconds.
                    </p>
                  </div>
                  <LoadingButton
                    variant="destructive"
                    size="sm"
                    onClick={() => stopMutation.mutate()}
                    loading={stopMutation.isPending}
                  >
                    <Square className="mr-2 h-3 w-3" />
                    Cancel
                  </LoadingButton>
                </div>
              )}

              {!hasInstance && (
                <LoadingButton
                  onClick={() => launchMutation.mutate()}
                  loading={launchMutation.isPending}
                >
                  <Play className="mr-2 h-4 w-4" />
                  Launch Workspace
                </LoadingButton>
              )}

              {instanceReady && (
                <>
                  <div className="flex items-center gap-3 flex-wrap">
                    {assignment.evaluation_uploaded && (
                      <LoadingButton
                        onClick={() => submitMutation.mutate()}
                        loading={submitMutation.isPending}
                      >
                        <Send className="mr-2 h-4 w-4" />
                        Submit Solution
                      </LoadingButton>
                    )}
                    {!examLocked && (
                      <Button
                        variant="outline"
                        onClick={() => window.open(instanceUrl, "_blank")}
                      >
                        <ExternalLink className="mr-2 h-4 w-4" />
                        Open in New Tab
                      </Button>
                    )}
                    {/* Stop is always available — during the exam a student
                        can stop and relaunch (e.g. to recover a broken pod)
                        without finishing. */}
                    <LoadingButton
                      variant={examLocked ? "outline" : "destructive"}
                      size="sm"
                      onClick={() => stopMutation.mutate()}
                      loading={stopMutation.isPending}
                    >
                      <Square className="mr-2 h-3 w-3" />
                      {examLocked ? "Stop Workspace" : "Stop"}
                    </LoadingButton>
                    {examLocked && (
                      <LoadingButton
                        variant="destructive"
                        size="sm"
                        onClick={finishExam}
                        loading={finishing}
                      >
                        <ShieldCheck className="mr-2 h-3 w-3" />
                        Finish &amp; Exit Exam
                      </LoadingButton>
                    )}
                  </div>

                  {instanceUrl && (
                    <div className="rounded-lg border overflow-hidden">
                      <iframe
                        src={instanceUrl}
                        className="w-full border-0"
                        style={{ height: "70vh" }}
                        allow="clipboard-read; clipboard-write"
                        title="VS Code Workspace"
                      />
                    </div>
                  )}
                </>
              )}
            </CardContent>
          </Card>
        )}

      {/* Submissions Table */}
      {displayCount > 0 && (
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-lg">
                  {isProfessor ? "All Submissions" : "Your Submissions"}
                </CardTitle>
                <CardDescription>{displayCount} submission(s)</CardDescription>
              </div>
              {isProfessor && (
                <div className="flex items-center gap-2">
                  <div className="relative w-56">
                    <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                    <Input
                      placeholder="Filter by student name..."
                      value={studentFilter}
                      onChange={(e) => setStudentFilter(e.target.value)}
                      className="pl-8"
                    />
                  </div>
                  <div className="relative w-56">
                    <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                    <Input
                      placeholder="Filter by submission ID..."
                      value={submissionIdFilter}
                      onChange={(e) => setSubmissionIdFilter(e.target.value)}
                      className="pl-8 pr-8"
                    />
                    {submissionIdFilter && (
                      <button
                        type="button"
                        className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground text-sm"
                        onClick={() => setSubmissionIdFilter("")}
                      >
                        ✕
                      </button>
                    )}
                  </div>
                </div>
              )}
            </div>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  {isProfessor && <TableHead>Student</TableHead>}
                  <TableHead>Status</TableHead>
                  <TableHead>Score</TableHead>
                  <TableHead>Submitted</TableHead>
                  <TableHead>Late</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {(displaySubmissions ?? []).map((sub: any) => {
                  const subId = sub.id
                  const isExpanded = expandedSubId === subId

                  return (
                    <SubmissionRowGroup
                      key={subId}
                      sub={sub}
                      isProfessor={isProfessor}
                      isExpanded={isExpanded}
                      expandedReport={isExpanded ? expandedReport : null}
                      loadingReport={isExpanded && loadingReport}
                      onToggle={() => toggleExpand(subId, sub.report)}
                      onRefresh={() => refreshMutation.mutate(subId)}
                      refreshPending={refreshMutation.isPending}
                    />
                  )
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

// ── Submission Row + Expandable Report ────────────────────────

function SubmissionRowGroup({
  sub,
  isProfessor,
  isExpanded,
  expandedReport,
  loadingReport,
  onToggle,
  onRefresh,
  refreshPending,
}: {
  sub: any
  isProfessor: boolean
  isExpanded: boolean
  expandedReport: any
  loadingReport: boolean
  onToggle: () => void
  onRefresh: () => void
  refreshPending: boolean
}) {
  const colSpan = isProfessor ? 7 : 6
  const canExpand = sub.status === "completed" || sub.status === "failed"

  return (
    <>
      <TableRow
        className={canExpand ? "cursor-pointer" : ""}
        onClick={canExpand ? onToggle : undefined}
        onKeyDown={
          canExpand
            ? (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault()
                  onToggle()
                }
              }
            : undefined
        }
        tabIndex={canExpand ? 0 : undefined}
        role={canExpand ? "button" : undefined}
      >
        <TableCell className="font-mono text-xs">
          {sub.vm_submission_id}
        </TableCell>
        {isProfessor && (
          <TableCell>
            <div className="flex flex-col">
              <span className="text-sm font-medium">
                {sub.student_name || "—"}
              </span>
              <span className="text-xs text-muted-foreground">
                {sub.student_email || sub.student_id?.slice(0, 8)}
              </span>
            </div>
          </TableCell>
        )}
        <TableCell>
          <StatusBadge status={sub.status} />
        </TableCell>
        <TableCell>
          {sub.status === "completed" && sub.earned_points != null
            ? `${sub.earned_points}/${sub.total_points} (${sub.percentage}%)`
            : "—"}
        </TableCell>
        <TableCell className="text-sm text-muted-foreground">
          {new Date(sub.submitted_at).toLocaleString()}
        </TableCell>
        <TableCell>
          {sub.is_late && (
            <Badge variant="destructive" className="text-xs">
              Late
            </Badge>
          )}
        </TableCell>
        <TableCell>
          <div className="flex items-center gap-1">
            {(sub.status === "pending" || sub.status === "running") && (
              <Button
                variant="ghost"
                size="sm"
                onClick={(e) => {
                  e.stopPropagation()
                  onRefresh()
                }}
                disabled={refreshPending}
              >
                <Loader2
                  className={`h-3 w-3 ${refreshPending ? "animate-spin" : ""}`}
                />
              </Button>
            )}
            {canExpand && (
              <Button variant="ghost" size="sm" onClick={onToggle}>
                {isExpanded ? (
                  <ChevronUp className="h-3 w-3" />
                ) : (
                  <ChevronDown className="h-3 w-3" />
                )}
              </Button>
            )}
          </div>
        </TableCell>
      </TableRow>

      {isExpanded && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={colSpan} className="p-0">
            <div className="border-t bg-muted/30 px-4 py-4">
              {loadingReport ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground py-4 justify-center">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading report...
                </div>
              ) : expandedReport ? (
                <ReportDetails
                  report={expandedReport}
                  isProfessor={isProfessor}
                />
              ) : (
                <p className="text-sm text-muted-foreground text-center py-4">
                  No detailed report available.
                </p>
              )}
            </div>
          </TableCell>
        </TableRow>
      )}
    </>
  )
}

// ── Report Details Component ──────────────────────────────────

function ReportDetails({
  report,
  isProfessor,
}: {
  report: any
  isProfessor: boolean
}) {
  if (!report || !report.stages) {
    return (
      <p className="text-sm text-muted-foreground">
        Report data not available.
      </p>
    )
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Summary bar */}
      <div className="flex items-center gap-4 text-sm">
        <span className="font-medium">
          Score: {report.earned_points}/{report.total_points} (
          {report.percentage}%)
        </span>
        {report.aborted && (
          <Badge variant="destructive" className="text-xs">
            Pipeline Aborted
          </Badge>
        )}
      </div>

      {/* Stage results */}
      {report.stages.map((stage: any, i: number) => (
        <StageResult key={i} stage={stage} isProfessor={isProfessor} />
      ))}
    </div>
  )
}

function StageResult({
  stage,
  isProfessor,
}: {
  stage: any
  isProfessor: boolean
}) {
  const [open, setOpen] = useState(
    // Auto-open failed stages
    !stage.result?.passed && !stage.skipped,
  )
  const result = stage.result || {}
  const passed = result.passed
  const skipped = stage.skipped

  return (
    <div className="rounded-lg border">
      <button
        type="button"
        className="flex items-center justify-between w-full px-4 py-3 text-left hover:bg-muted/50 transition-colors"
        onClick={() => setOpen(!open)}
      >
        <div className="flex items-center gap-3">
          {skipped ? (
            <span className="h-4 w-4 text-muted-foreground">—</span>
          ) : passed ? (
            <CheckCircle className="h-4 w-4 text-green-500" />
          ) : (
            <XCircle className="h-4 w-4 text-destructive" />
          )}
          <span className="text-sm font-medium">{stage.name}</span>
          <Badge variant="outline" className="text-xs">
            {stage.type}
          </Badge>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-sm text-muted-foreground">
            {stage.points_earned}/{stage.points_possible} pts
          </span>
          {open ? (
            <ChevronUp className="h-3 w-3" />
          ) : (
            <ChevronDown className="h-3 w-3" />
          )}
        </div>
      </button>

      {open && (
        <div className="border-t px-4 py-3">
          {skipped && (
            <p className="text-sm text-muted-foreground">
              {result.error || "Skipped"}
            </p>
          )}

          {!skipped && stage.type === "test-suite" && result.test_results && (
            <TestSuiteDetails result={result} isProfessor={isProfessor} />
          )}

          {!skipped && stage.type === "build" && (
            <BuildDetails result={result} isProfessor={isProfessor} />
          )}

          {!skipped && stage.type === "lint" && <LintDetails result={result} />}

          {!skipped && stage.type === "custom" && (
            <CustomDetails result={result} isProfessor={isProfessor} />
          )}
        </div>
      )}
    </div>
  )
}

// ── Test Suite Details ────────────────────────────────────────

function TestSuiteDetails({
  result,
  isProfessor,
}: {
  result: any
  isProfessor: boolean
}) {
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-muted-foreground">
        {result.tests_passed}/{result.tests_total} tests passed
      </p>
      <div className="flex flex-col gap-1">
        {result.test_results.map((t: any, i: number) => (
          <TestCaseRow key={i} test={t} isProfessor={isProfessor} />
        ))}
      </div>
    </div>
  )
}

function TestCaseRow({
  test,
  isProfessor,
}: {
  test: any
  isProfessor: boolean
}) {
  const [detailOpen, setDetailOpen] = useState(false)
  const hasProfessorDetails =
    isProfessor &&
    !test.passed &&
    (test.expected_preview || test.actual_preview || test.diff)

  const headerContent = (
    <>
      <div className="flex items-center gap-2">
        {test.passed ? (
          <CheckCircle className="h-3.5 w-3.5 text-green-500 shrink-0" />
        ) : (
          <XCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
        )}
        <span className="text-sm font-mono">{test.test}</span>
      </div>
      <div className="flex items-center gap-2">
        {test.execution_time != null && (
          <span className="text-xs text-muted-foreground">
            {test.execution_time}s
          </span>
        )}
        {!test.passed && test.error && !hasProfessorDetails && (
          <span className="text-xs text-destructive max-w-xs truncate">
            {test.error}
          </span>
        )}
        {hasProfessorDetails && (
          <span className="text-xs text-muted-foreground">
            {detailOpen ? (
              <ChevronUp className="h-3 w-3" />
            ) : (
              <ChevronDown className="h-3 w-3" />
            )}
          </span>
        )}
      </div>
    </>
  )

  return (
    <div className="rounded border">
      {hasProfessorDetails ? (
        <button
          type="button"
          className="flex items-center justify-between px-3 py-2 w-full text-left cursor-pointer hover:bg-muted/50"
          onClick={() => setDetailOpen(!detailOpen)}
        >
          {headerContent}
        </button>
      ) : (
        <div className="flex items-center justify-between px-3 py-2">
          {headerContent}
        </div>
      )}

      {/* Professor: detailed expected vs actual */}
      {hasProfessorDetails && detailOpen && (
        <div className="border-t px-3 py-3 bg-muted/20">
          {test.error && (
            <p className="text-xs text-destructive mb-2">{test.error}</p>
          )}
          <div className="grid gap-3 md:grid-cols-2">
            {test.expected_preview && (
              <div>
                <p className="text-xs font-medium text-muted-foreground mb-1">
                  Expected Output
                </p>
                <pre className="text-xs font-mono bg-green-50 dark:bg-green-950/30 border border-green-200 dark:border-green-900 rounded p-2 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
                  {test.expected_preview}
                </pre>
              </div>
            )}
            {test.actual_preview && (
              <div>
                <p className="text-xs font-medium text-muted-foreground mb-1">
                  Actual Output
                </p>
                <pre className="text-xs font-mono bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 rounded p-2 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
                  {test.actual_preview}
                </pre>
              </div>
            )}
          </div>
          {test.diff && (
            <div className="mt-3">
              <p className="text-xs font-medium text-muted-foreground mb-1">
                Diff
              </p>
              <pre className="text-xs font-mono bg-muted/50 border rounded p-2 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
                {test.diff}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Build / Lint / Custom Details ─────────────────────────────

function BuildDetails({
  result,
  isProfessor,
}: {
  result: any
  isProfessor: boolean
}) {
  if (result.passed) {
    return <p className="text-sm text-green-600">Compilation successful.</p>
  }
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-destructive">Compilation failed.</p>
      {isProfessor && result.stderr && (
        <pre className="text-xs font-mono bg-muted/50 border rounded p-2 whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
          {result.stderr}
        </pre>
      )}
      {!isProfessor && (
        <p className="text-xs text-muted-foreground">
          Check your code for syntax errors and try again.
        </p>
      )}
    </div>
  )
}

function LintDetails({ result }: { result: any }) {
  return (
    <div className="flex flex-col gap-2">
      <p
        className={`text-sm ${result.passed ? "text-green-600" : "text-destructive"}`}
      >
        {result.passed ? "Style check passed." : "Style check failed."}
      </p>
      {result.output && (
        <pre className="text-xs font-mono bg-muted/50 border rounded p-2 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
          {result.output}
        </pre>
      )}
    </div>
  )
}

function CustomDetails({
  result,
  isProfessor,
}: {
  result: any
  isProfessor: boolean
}) {
  return (
    <div className="flex flex-col gap-2">
      <p
        className={`text-sm ${result.passed ? "text-green-600" : "text-destructive"}`}
      >
        {result.passed ? "Check passed." : "Check failed."}
      </p>
      {result.output && (
        <pre className="text-xs font-mono bg-muted/50 border rounded p-2 whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
          {result.output}
        </pre>
      )}
      {isProfessor && result.error && (
        <p className="text-xs text-destructive">{result.error}</p>
      )}
    </div>
  )
}

// ── Delete Assignment Dialog (draft only) ─────────────────────

function DeleteAssignmentDialog({
  assignmentId,
  title,
  onDeleted,
}: {
  assignmentId: string
  title: string
  onDeleted: () => void
}) {
  const [open, setOpen] = useState(false)
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const deleteMutation = useMutation({
    mutationFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}`, { method: "DELETE" }),
    onSuccess: (data: any) => {
      showSuccessToast(data?.message || "Assignment deleted")
      setOpen(false)
      onDeleted()
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button
          size="sm"
          variant="outline"
          className="text-destructive hover:text-destructive"
        >
          <Trash2 className="mr-2 h-3.5 w-3.5" />
          Delete
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete draft assignment?</DialogTitle>
          <DialogDescription>
            This will permanently delete{" "}
            <span className="font-medium text-foreground">{title}</span>. Only
            draft assignments can be deleted, and this action cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">Cancel</Button>
          </DialogClose>
          <LoadingButton
            variant="destructive"
            onClick={() => deleteMutation.mutate()}
            loading={deleteMutation.isPending}
          >
            Delete
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ── Publish Dialog ────────────────────────────────────────────

function PublishDialog({
  assignmentId,
  courseId,
  open,
  onOpenChange,
}: {
  assignmentId: string
  courseId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const [selectedGroups, setSelectedGroups] = useState<string[]>([])
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const { data: enrollments, isLoading } = useQuery({
    queryKey: ["enrollments", courseId],
    queryFn: () => apiJson(`/api/v1/courses/${courseId}/enrollments/`),
    enabled: open,
  })

  const publishMutation = useMutation({
    mutationFn: () =>
      fetch(`${OpenAPI.BASE}/api/v1/assignments/${assignmentId}/publish`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${localStorage.getItem("access_token")}`,
        },
        body: JSON.stringify({ group_ids: selectedGroups }),
      }).then(async (r) => {
        if (!r.ok) {
          const b = await r.json().catch(() => ({}))
          throw new Error(b.detail || "Publish failed")
        }
        return r.json()
      }),
    onSuccess: () => {
      showSuccessToast("Assignment published — selected groups notified")
      onOpenChange(false)
      setSelectedGroups([])
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
      qc.invalidateQueries({ queryKey: ["assignment-groups", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const toggle = (id: string) =>
    setSelectedGroups((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    )

  const selectAll = () => {
    if (!enrollments) return
    setSelectedGroups(enrollments.map((e: any) => e.group_id))
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Publish Assignment</DialogTitle>
          <DialogDescription>
            Select which enrolled groups will be able to see this assignment.
            Only students in selected groups will be notified and have access.
          </DialogDescription>
        </DialogHeader>
        <div className="py-4 max-h-80 overflow-y-auto">
          {isLoading ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              Loading enrolled groups...
            </p>
          ) : !enrollments || enrollments.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              No groups are enrolled in this course. An administrator must
              enroll groups first.
            </p>
          ) : (
            <>
              <div className="flex justify-end mb-2">
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-xs"
                  onClick={selectAll}
                >
                  Select all
                </Button>
              </div>
              <div className="flex flex-col gap-2">
                {enrollments.map((e: any) => (
                  <label
                    key={e.group_id}
                    htmlFor={`enrollment-${e.group_id}`}
                    className="flex items-center gap-3 p-2 rounded-md hover:bg-muted cursor-pointer"
                  >
                    <Checkbox
                      id={`enrollment-${e.group_id}`}
                      checked={selectedGroups.includes(e.group_id)}
                      onCheckedChange={() => toggle(e.group_id)}
                    />
                    <div className="flex flex-col">
                      <span className="text-sm font-medium">
                        {e.group_name}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {e.member_count} member
                        {e.member_count !== 1 ? "s" : ""}
                      </span>
                    </div>
                  </label>
                ))}
              </div>
            </>
          )}
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">Cancel</Button>
          </DialogClose>
          <LoadingButton
            onClick={() => publishMutation.mutate()}
            loading={publishMutation.isPending}
            disabled={selectedGroups.length === 0}
          >
            Publish to {selectedGroups.length} group
            {selectedGroups.length !== 1 ? "s" : ""}
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ── Exam finished (student locked out) ────────────────────────

function ExamFinishedCard() {
  return (
    <Card className="border-green-300 dark:border-green-900">
      <CardHeader>
        <CardTitle className="text-lg flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-green-600" />
          You have finished this exam
        </CardTitle>
        <CardDescription>
          Your exam session is over, so the workspace is closed and you can no
          longer launch it or submit. You can still review your submissions and
          results below.
        </CardDescription>
      </CardHeader>
    </Card>
  )
}

// ── Safe Exam Browser gate (student, not in SEB) ──────────────

function SebGate({
  assignmentId,
  title,
}: {
  assignmentId: string
  title: string
}) {
  const { showErrorToast } = useCustomToast()
  const [downloading, setDownloading] = useState(false)

  const handleDownload = async () => {
    setDownloading(true)
    try {
      await downloadSebFile(assignmentId)
    } catch (e) {
      showErrorToast((e as Error).message)
    } finally {
      setDownloading(false)
    }
  }

  return (
    <Card className="border-amber-300 dark:border-amber-900">
      <CardHeader>
        <CardTitle className="text-lg flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-amber-600" />
          Safe Exam Browser required
        </CardTitle>
        <CardDescription>
          “{title}” is a locked-down exam. You can only open its workspace from
          inside Safe Exam Browser (SEB) — the platform will not start a
          workspace for any other browser.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ol className="list-decimal space-y-1.5 pl-5 text-sm text-muted-foreground">
          <li>
            Install Safe Exam Browser from{" "}
            <a
              href="https://safeexambrowser.org/download_en.html"
              target="_blank"
              rel="noreferrer"
              className="text-primary underline"
            >
              safeexambrowser.org
            </a>{" "}
            if you don't have it yet.
          </li>
          <li>
            Download the exam configuration for this assignment and open it.
            SEB will start and bring you back here automatically.
          </li>
          <li>
            Sign in inside SEB and launch your workspace. You will not be able
            to reach other assignments until you quit the exam.
          </li>
        </ol>
        <div>
          <LoadingButton onClick={handleDownload} loading={downloading}>
            <Download className="mr-2 h-4 w-4" />
            Download SEB configuration
          </LoadingButton>
        </div>
      </CardContent>
    </Card>
  )
}

// ── Sub-components ────────────────────────────────────────────

function StatusBadge({ status }: { status: string }) {
  switch (status) {
    case "completed":
      return (
        <span className="inline-flex items-center gap-1 text-green-600 text-sm">
          <CheckCircle className="h-3.5 w-3.5" /> Completed
        </span>
      )
    case "failed":
      return (
        <span className="inline-flex items-center gap-1 text-destructive text-sm">
          <XCircle className="h-3.5 w-3.5" /> Failed
        </span>
      )
    case "running":
      return (
        <span className="inline-flex items-center gap-1 text-blue-500 text-sm">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Running
        </span>
      )
    default:
      return (
        <span className="inline-flex items-center gap-1 text-muted-foreground text-sm">
          <Loader2 className="h-3.5 w-3.5" /> Pending
        </span>
      )
  }
}

// ── Assignment Settings Card ──────────────────────────────────

function toLocalDatetimeString(isoString: string): string {
  const d = new Date(isoString)
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, "0")
  const day = String(d.getDate()).padStart(2, "0")
  const h = String(d.getHours()).padStart(2, "0")
  const min = String(d.getMinutes()).padStart(2, "0")
  return `${y}-${m}-${day}T${h}:${min}`
}

function AssignmentSettingsCard({
  assignment,
  assignmentId,
}: {
  assignment: any
  assignmentId: string
}) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const [editOpen, setEditOpen] = useState(false)
  const [editImage, setEditImage] = useState(assignment.image_name || "")
  const [editDeadline, setEditDeadline] = useState(
    assignment.deadline ? toLocalDatetimeString(assignment.deadline) : "",
  )
  const [editInternetAllowed, setEditInternetAllowed] = useState(
    assignment.internet_allowed ?? true,
  )
  const [editSharedDirAllowed, setEditSharedDirAllowed] = useState(
    assignment.shared_dir_allowed ?? true,
  )
  const [editSebRequired, setEditSebRequired] = useState(
    assignment.seb_required ?? false,
  )
  const [editSebConfigKey, setEditSebConfigKey] = useState("")
  const [editSebBeks, setEditSebBeks] = useState("")
  const [sebDownloading, setSebDownloading] = useState(false)
  const [sebUploaded, setSebUploaded] = useState(false)
  const [sebUploading, setSebUploading] = useState(false)
  const sebFileRef = useRef<HTMLInputElement>(null)

  const [editAiTutorEnabled, setEditAiTutorEnabled] = useState(
    assignment.ai_tutor_enabled ?? false,
  )
  const [courseUploaded, setCourseUploaded] = useState(
    assignment.course_materials_uploaded ?? false,
  )
  const [courseUploading, setCourseUploading] = useState(false)
  const courseFileRef = useRef<HTMLInputElement>(null)

  const uploadCourseMaterials = async () => {
    const f = courseFileRef.current?.files?.[0]
    if (!f) {
      showErrorToast("Choose a .zip/.tar.gz of course PDFs (or a single .pdf)")
      return
    }
    setCourseUploading(true)
    try {
      const fd = new FormData()
      fd.append("file", f)
      const res = await api(
        `/api/v1/assignments/${assignmentId}/course-materials`,
        { method: "POST", body: fd },
      )
      setCourseUploaded(true)
      if (courseFileRef.current) courseFileRef.current.value = ""
      showSuccessToast(res?.message || "Course materials indexed")
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
    } catch (e) {
      showErrorToast((e as Error).message)
    } finally {
      setCourseUploading(false)
    }
  }

  // The SEB keys are not part of the public assignment payload (they would leak
  // to students). Fetch them from the professor-only endpoint when the dialog
  // opens so the fields pre-fill with whatever was saved.
  const loadSebKeys = async () => {
    try {
      const cfg = await apiJson(
        `/api/v1/assignments/${assignmentId}/seb-config`,
      )
      setEditSebRequired(cfg.seb_required ?? false)
      setEditSebConfigKey(cfg.seb_config_key ?? "")
      setEditSebBeks(cfg.seb_browser_exam_keys ?? "")
      setSebUploaded(cfg.seb_config_uploaded ?? false)
    } catch {
      // Keep whatever defaults are already in state.
    }
  }

  const uploadSebFile = async () => {
    const f = sebFileRef.current?.files?.[0]
    if (!f) {
      showErrorToast("Choose the .seb file saved by the SEB Config Tool")
      return
    }
    setSebUploading(true)
    try {
      const fd = new FormData()
      fd.append("file", f)
      await api(`/api/v1/assignments/${assignmentId}/seb-file`, {
        method: "POST",
        body: fd,
      })
      setSebUploaded(true)
      if (sebFileRef.current) sebFileRef.current.value = ""
      showSuccessToast("Exam config uploaded — students will launch with it")
    } catch (e) {
      showErrorToast((e as Error).message)
    } finally {
      setSebUploading(false)
    }
  }

  const [imageSearch, setImageSearch] = useState("")
  const [imageDropdownOpen, setImageDropdownOpen] = useState(false)
  const comboboxRef = useRef<HTMLDivElement>(null)

  const { data: availableImages } = useQuery({
    queryKey: ["workspace-images"],
    queryFn: () =>
      fetch(`${OpenAPI.BASE}/api/v1/workspaces/images`, {
        headers: {
          Authorization: `Bearer ${localStorage.getItem("access_token")}`,
        },
      }).then((r) => r.json()),
    enabled: editOpen,
  })

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (
        comboboxRef.current &&
        !comboboxRef.current.contains(e.target as Node)
      ) {
        setImageDropdownOpen(false)
      }
    }
    document.addEventListener("mousedown", handleClick)
    return () => document.removeEventListener("mousedown", handleClick)
  }, [])

  const filteredImages =
    (availableImages as any[] | undefined)?.filter((img: any) =>
      img.image_name.toLowerCase().includes(imageSearch.toLowerCase()),
    ) ?? []

  const updateMutation = useMutation({
    mutationFn: () =>
      fetch(`${OpenAPI.BASE}/api/v1/assignments/${assignmentId}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${localStorage.getItem("access_token")}`,
        },
        body: JSON.stringify({
          image_name: editImage || undefined,
          deadline: editDeadline ? new Date(editDeadline).toISOString() : null,
          internet_allowed: editInternetAllowed,
          shared_dir_allowed: editSharedDirAllowed,
          ai_tutor_enabled: editAiTutorEnabled,
          seb_required: editSebRequired,
          seb_config_key: editSebConfigKey.trim() || null,
          seb_browser_exam_keys: editSebBeks.trim() || null,
        }),
      }).then(async (r) => {
        if (!r.ok) {
          const b = await r.json().catch(() => ({}))
          throw new Error(b.detail || "Update failed")
        }
        return r.json()
      }),
    onSuccess: () => {
      showSuccessToast("Assignment updated")
      setEditOpen(false)
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  // SEB keys and the uploaded exam config must be set together, or not at all.
  const handleSave = () => {
    if (editSebRequired) {
      const hasKey = !!(editSebConfigKey.trim() || editSebBeks.trim())
      if (hasKey && !sebUploaded) {
        showErrorToast(
          "Upload the .seb file you saved in the SEB Config Tool — you pasted a key but no exam config is uploaded.",
        )
        return
      }
      if (sebUploaded && !hasKey) {
        showErrorToast(
          "Paste the Config Key (and/or Browser Exam Key) for the uploaded exam config.",
        )
        return
      }
    }
    updateMutation.mutate()
  }

  return (
    <>
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">Assignment Settings</CardTitle>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setEditImage(assignment.image_name || "")
                setEditDeadline(
                  assignment.deadline
                    ? toLocalDatetimeString(assignment.deadline)
                    : "",
                )
                setEditInternetAllowed(assignment.internet_allowed ?? true)
                setEditSharedDirAllowed(assignment.shared_dir_allowed ?? true)
                setEditSebRequired(assignment.seb_required ?? false)
                setEditAiTutorEnabled(assignment.ai_tutor_enabled ?? false)
                setCourseUploaded(assignment.course_materials_uploaded ?? false)
                void loadSebKeys()
                setImageSearch("")
                setEditOpen(true)
              }}
            >
              <Pencil className="mr-2 h-3 w-3" />
              Edit
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <span className="text-sm text-muted-foreground inline-flex items-center gap-1.5">
                Workspace Image
                <InfoTooltip>
                  A preconfigured coding environment (compiler, tools, starter
                  files) that students open in VS Code when they work on this
                  assignment.
                </InfoTooltip>
              </span>
              <p className="text-sm font-medium mt-0.5">
                {assignment.image_name ? (
                  <Badge variant="outline">{assignment.image_name}</Badge>
                ) : (
                  <span className="text-muted-foreground">Not set</span>
                )}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground">Deadline</span>
              <p className="text-sm font-medium mt-0.5">
                {assignment.deadline
                  ? new Date(assignment.deadline).toLocaleDateString("en-US", {
                      year: "numeric",
                      month: "long",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })
                  : "No deadline"}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground inline-flex items-center gap-1.5">
                Internet Access
                <InfoTooltip>
                  Controls whether student workspaces for this assignment can
                  reach the internet (e.g. to install packages or extensions).
                </InfoTooltip>
              </span>
              <p className="text-sm font-medium mt-0.5">
                {(assignment.internet_allowed ?? true) ? (
                  <span className="text-green-600">Allowed</span>
                ) : (
                  <span className="text-amber-600">Blocked</span>
                )}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground inline-flex items-center gap-1.5">
                Shared Directory
                <InfoTooltip>
                  Controls whether student workspaces for this assignment mount
                  the per-user shared directory (scratch space shared across a
                  student's pods and assignments).
                </InfoTooltip>
              </span>
              <p className="text-sm font-medium mt-0.5">
                {(assignment.shared_dir_allowed ?? true) ? (
                  <span className="text-green-600">Enabled</span>
                ) : (
                  <span className="text-amber-600">Disabled</span>
                )}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground inline-flex items-center gap-1.5">
                Safe Exam Browser
                <InfoTooltip>
                  When required, students can only enter and start this
                  assignment from inside Safe Exam Browser, and the in-app
                  navigation to other assignments/resources is hidden while the
                  exam runs.
                </InfoTooltip>
              </span>
              <p className="text-sm font-medium mt-0.5">
                {assignment.seb_required ? (
                  <span className="inline-flex items-center gap-1 text-amber-600">
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Required
                  </span>
                ) : (
                  <span className="text-muted-foreground">Not required</span>
                )}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground">
                Evaluation Status
              </span>
              <p className="text-sm font-medium mt-0.5">
                {assignment.evaluation_uploaded ? (
                  <span className="inline-flex items-center gap-1 text-green-600">
                    <CheckCircle className="h-3.5 w-3.5" />
                    Uploaded
                    {assignment.pipeline_config && (
                      <span className="text-muted-foreground font-normal ml-1">
                        ({assignment.pipeline_config.stages} stages,{" "}
                        {assignment.pipeline_config.total_points} pts)
                      </span>
                    )}
                  </span>
                ) : (
                  <span className="text-muted-foreground">Not uploaded</span>
                )}
              </p>
            </div>
            <div>
              <span className="text-sm text-muted-foreground inline-flex items-center gap-1.5">
                AI Tutor
                <InfoTooltip>
                  When enabled, student workspaces for this assignment get the
                  ai-learning Socratic tutor extension (Gemma-backed), grounded
                  in the course materials uploaded below.
                </InfoTooltip>
              </span>
              <p className="text-sm font-medium mt-0.5">
                {assignment.ai_tutor_enabled ? (
                  <span className="inline-flex items-center gap-1 text-green-600">
                    Enabled
                    {assignment.course_materials_uploaded && (
                      <span className="text-muted-foreground font-normal ml-1">
                        (materials indexed)
                      </span>
                    )}
                  </span>
                ) : (
                  <span className="text-muted-foreground">Disabled</span>
                )}
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit Assignment</DialogTitle>
            <DialogDescription>
              Update workspace image, deadline, and internet access.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-4">
            <div className="grid gap-2">
              <Label className="flex items-center gap-1.5">
                Workspace Image
                <InfoTooltip>
                  A preconfigured coding environment (compiler, tools, starter
                  files) that students open in VS Code when they work on this
                  assignment.
                </InfoTooltip>
              </Label>
              <div className="relative" ref={comboboxRef}>
                <Input
                  placeholder="Search images..."
                  value={editImage ? editImage : imageSearch}
                  onChange={(e) => {
                    setImageSearch(e.target.value)
                    setEditImage("")
                    setImageDropdownOpen(true)
                  }}
                  onFocus={() => setImageDropdownOpen(true)}
                  className={editImage ? "pr-8" : ""}
                />
                {editImage && (
                  <button
                    type="button"
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground text-sm"
                    onClick={() => {
                      setEditImage("")
                      setImageSearch("")
                    }}
                  >
                    ✕
                  </button>
                )}
                {imageDropdownOpen && !editImage && (
                  <div className="absolute z-50 mt-1 w-full rounded-md border bg-popover shadow-md">
                    <div className="max-h-48 overflow-y-auto p-1">
                      {filteredImages.length > 0 ? (
                        filteredImages.map((img: any) => (
                          <button
                            key={img.image_name}
                            type="button"
                            className="flex w-full items-center rounded-sm px-2 py-1.5 text-sm hover:bg-accent hover:text-accent-foreground cursor-default"
                            onClick={() => {
                              setEditImage(img.image_name)
                              setImageSearch("")
                              setImageDropdownOpen(false)
                            }}
                          >
                            {img.image_name}
                          </button>
                        ))
                      ) : (
                        <p className="px-2 py-3 text-center text-sm text-muted-foreground">
                          {(availableImages as any[] | undefined)?.length
                            ? "No matching images"
                            : "No images available yet."}
                        </p>
                      )}
                    </div>
                    <div className="border-t p-1">
                      <button
                        type="button"
                        className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-sm text-primary hover:bg-accent cursor-default"
                        onClick={() => {
                          setImageDropdownOpen(false)
                          setEditOpen(false)
                          navigate({ to: "/workspaces" })
                        }}
                      >
                        <Hammer className="h-3.5 w-3.5" />
                        Build new image…
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
            <div className="grid gap-2">
              <Label>Deadline</Label>
              <div className="flex items-center gap-2">
                <Input
                  type="datetime-local"
                  value={editDeadline}
                  onChange={(e) => setEditDeadline(e.target.value)}
                  className="flex-1"
                />
                {editDeadline && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setEditDeadline("")}
                    className="text-muted-foreground"
                  >
                    Clear
                  </Button>
                )}
              </div>
            </div>
            <div className="flex items-start gap-2">
              <Checkbox
                id="edit-internet-allowed"
                checked={editInternetAllowed}
                onCheckedChange={(v) => setEditInternetAllowed(v === true)}
                className="mt-0.5"
              />
              <div className="grid gap-1 leading-none">
                <Label
                  htmlFor="edit-internet-allowed"
                  className="flex items-center gap-1.5"
                >
                  Allow internet access
                  <InfoTooltip>
                    When enabled, student workspaces for this assignment can
                    reach the internet (install packages, extensions, etc.).
                    Disable to restrict workspaces to in-cluster resources
                    only. Takes effect for workspaces launched after the
                    change.
                  </InfoTooltip>
                </Label>
              </div>
            </div>
            <div className="flex items-start gap-2">
              <Checkbox
                id="edit-shared-dir-allowed"
                checked={editSharedDirAllowed}
                onCheckedChange={(v) => setEditSharedDirAllowed(v === true)}
                className="mt-0.5"
              />
              <div className="grid gap-1 leading-none">
                <Label
                  htmlFor="edit-shared-dir-allowed"
                  className="flex items-center gap-1.5"
                >
                  Allow shared directory
                  <InfoTooltip>
                    When enabled, each student's workspace mounts their personal
                    shared directory (scratch space shared across their pods and
                    assignments). Disable for an isolated workspace with no
                    shared storage. Takes effect for workspaces launched after
                    the change.
                  </InfoTooltip>
                </Label>
              </div>
            </div>

            {/* AI Tutor */}
            <div className="flex items-start gap-2">
              <Checkbox
                id="edit-ai-tutor"
                checked={editAiTutorEnabled}
                onCheckedChange={(v) => setEditAiTutorEnabled(v === true)}
                className="mt-0.5"
              />
              <div className="grid gap-1 leading-none">
                <Label
                  htmlFor="edit-ai-tutor"
                  className="flex items-center gap-1.5"
                >
                  Enable AI tutor
                  <InfoTooltip>
                    When enabled, student workspaces for this assignment install
                    the ai-learning Socratic tutor extension (Gemma-backed
                    variants + provocations + feedback). Its feedback is grounded
                    in the course materials you upload below. Takes effect for
                    workspaces launched after the change.
                  </InfoTooltip>
                </Label>
              </div>
            </div>

            {editAiTutorEnabled && (
              <div className="ml-6 grid gap-3 rounded-md border border-dashed p-3">
                <p className="text-xs text-muted-foreground">
                  Upload the course materials (a .zip / .tar.gz of PDFs, or a
                  single .pdf) the tutor's feedback agent should cite for this
                  assignment. Re-uploading replaces the previous corpus. Optional
                  — without it the tutor still works but cites only web sources.
                </p>
                <div className="grid gap-2">
                  <Label className="flex items-center gap-1.5">
                    Course materials (PDF archive)
                    {courseUploaded && (
                      <span className="inline-flex items-center gap-1 text-xs text-green-600">
                        <CheckCircle className="h-3.5 w-3.5" /> indexed
                      </span>
                    )}
                  </Label>
                  <div className="flex items-center gap-2">
                    <Input
                      ref={courseFileRef}
                      type="file"
                      accept=".zip,.tar.gz,.tgz,.tar,.pdf"
                      className="max-w-xs"
                    />
                    <LoadingButton
                      type="button"
                      size="sm"
                      variant="outline"
                      loading={courseUploading}
                      onClick={uploadCourseMaterials}
                    >
                      <Upload className="mr-2 h-4 w-4" />
                      Upload
                    </LoadingButton>
                  </div>
                </div>
              </div>
            )}

            {/* Safe Exam Browser */}
            <div className="flex items-start gap-2">
              <Checkbox
                id="edit-seb-required"
                checked={editSebRequired}
                onCheckedChange={(v) => setEditSebRequired(v === true)}
                className="mt-0.5"
              />
              <div className="grid gap-1 leading-none">
                <Label
                  htmlFor="edit-seb-required"
                  className="flex items-center gap-1.5"
                >
                  Require Safe Exam Browser
                  <InfoTooltip>
                    When enabled, students can only enter and start this
                    assignment from inside Safe Exam Browser. The platform
                    refuses to launch a workspace for any other browser, and the
                    in-app navigation to other assignments is hidden during the
                    exam. Configure this while the assignment is still a draft.
                  </InfoTooltip>
                </Label>
              </div>
            </div>

            {editSebRequired && (
              <div className="ml-6 grid gap-4 rounded-md border border-dashed p-3">
                <ol className="list-decimal space-y-1 pl-4 text-xs text-muted-foreground">
                  <li>Download the starter config below.</li>
                  <li>
                    Open it in the SEB Config Tool and press{" "}
                    <span className="font-medium">Save Settings</span>.
                  </li>
                  <li>
                    Copy the Config Key (and/or Browser Exam Key) from the Exam
                    tab into the fields below.
                  </li>
                  <li>
                    Upload that saved .seb here so students launch with the
                    matching file.
                  </li>
                </ol>
                <p className="text-xs text-muted-foreground">
                  Leave the keys empty to fall back to a weaker user-agent
                  check. If you don't upload a saved file, students get the
                  starter (its Config Key won't match a pasted key).
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <LoadingButton
                    type="button"
                    size="sm"
                    variant="outline"
                    loading={sebDownloading}
                    onClick={async () => {
                      setSebDownloading(true)
                      try {
                        await downloadSebFile(assignmentId, true)
                      } catch (e) {
                        showErrorToast((e as Error).message)
                      } finally {
                        setSebDownloading(false)
                      }
                    }}
                  >
                    <Download className="mr-2 h-4 w-4" />
                    Download starter (.seb)
                  </LoadingButton>
                </div>
                <div className="grid gap-2">
                  <Label className="flex items-center gap-1.5">
                    Upload saved exam config (.seb)
                    {sebUploaded && (
                      <span className="inline-flex items-center gap-1 text-xs text-green-600">
                        <CheckCircle className="h-3.5 w-3.5" /> uploaded
                      </span>
                    )}
                  </Label>
                  <div className="flex items-center gap-2">
                    <Input
                      ref={sebFileRef}
                      type="file"
                      accept=".seb"
                      className="max-w-xs"
                    />
                    <LoadingButton
                      type="button"
                      size="sm"
                      variant="outline"
                      loading={sebUploading}
                      onClick={uploadSebFile}
                    >
                      <Upload className="mr-2 h-4 w-4" />
                      Upload
                    </LoadingButton>
                  </div>
                </div>
                <div className="grid gap-2">
                  <Label
                    htmlFor="edit-seb-config-key"
                    className="flex items-center gap-1.5"
                  >
                    Config Key
                    <InfoTooltip>
                      Platform-independent key from the SEB Config Tool; stable
                      across SEB versions. Recommended for current SEB releases.
                    </InfoTooltip>
                  </Label>
                  <Input
                    id="edit-seb-config-key"
                    placeholder="64-character hex Config Key hash"
                    value={editSebConfigKey}
                    onChange={(e) => setEditSebConfigKey(e.target.value)}
                  />
                </div>
                <div className="grid gap-2">
                  <Label
                    htmlFor="edit-seb-beks"
                    className="flex items-center gap-1.5"
                  >
                    Browser Exam Keys
                    <InfoTooltip>
                      One Browser Exam Key per line. The BEK is specific to each
                      SEB build/platform, so add every version you support.
                    </InfoTooltip>
                  </Label>
                  <Textarea
                    id="edit-seb-beks"
                    placeholder="One Browser Exam Key per line"
                    rows={3}
                    value={editSebBeks}
                    onChange={(e) => setEditSebBeks(e.target.value)}
                  />
                </div>
              </div>
            )}
          </div>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Cancel</Button>
            </DialogClose>
            <LoadingButton
              onClick={handleSave}
              loading={updateMutation.isPending}
            >
              Save
            </LoadingButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

// ── Evaluation Upload Card ────────────────────────────────────

function EvalUploadCard({
  assignment,
  assignmentId,
}: {
  assignment: any
  assignmentId: string
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const qc = useQueryClient()
  const [uploadResult, setUploadResult] = useState<{
    type: "success" | "error"
    message: string
  } | null>(null)

  const uploadMutation = useMutation({
    mutationFn: async () => {
      const file = fileRef.current?.files?.[0]
      if (!file) throw new Error("Select an evaluation bundle (.tar.gz)")
      const fd = new FormData()
      fd.append("bundle", file)
      return fetch(
        `${OpenAPI.BASE}/api/v1/assignments/${assignmentId}/evaluation/`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${localStorage.getItem("access_token")}`,
          },
          body: fd,
        },
      ).then(async (r) => {
        const body = await r.json().catch(() => ({}))
        if (!r.ok) throw new Error(body.detail || "Upload failed")
        return body
      })
    },
    onSuccess: (data) => {
      const msg = `Evaluation uploaded: ${data.stages} stage(s), ${data.total_points} total points`
      showSuccessToast(msg)
      setUploadResult({ type: "success", message: msg })
      if (fileRef.current) fileRef.current.value = ""
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
    },
    onError: (e: Error) => {
      showErrorToast(e.message)
      setUploadResult({ type: "error", message: e.message })
    },
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base flex items-center gap-1.5">
          Evaluation Bundle
          <InfoTooltip>
            An archive (.tar.gz) holding the test suite and grading scripts the
            platform runs automatically against each student submission. It
            should contain a pipeline.json, a tests/ folder, and a scripts/
            folder.
          </InfoTooltip>
        </CardTitle>
        <CardDescription>
          Upload a .tar.gz containing pipeline.json, tests/, and scripts/.
          Points are set automatically from the pipeline's total_points.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {assignment.evaluation_uploaded && (
          <div className="flex items-center gap-3 p-3 rounded-md bg-muted/50">
            <CheckCircle className="h-4 w-4 text-green-500 shrink-0" />
            <div className="text-sm">
              <span className="font-medium">Evaluation active</span>
              {assignment.pipeline_config && (
                <span className="text-muted-foreground ml-1">
                  — {assignment.pipeline_config.stages} stage(s),{" "}
                  {assignment.pipeline_config.total_points} points
                </span>
              )}
            </div>
          </div>
        )}

        <div className="flex items-center gap-3">
          <Input
            ref={fileRef}
            type="file"
            accept=".tar.gz,.tgz"
            className="max-w-xs"
          />
          <LoadingButton
            size="sm"
            variant="outline"
            onClick={() => {
              setUploadResult(null)
              uploadMutation.mutate()
            }}
            loading={uploadMutation.isPending}
            disabled={!assignment.image_name}
          >
            <Upload className="mr-2 h-4 w-4" />
            {assignment.evaluation_uploaded ? "Re-upload" : "Upload"}
          </LoadingButton>
        </div>

        {!assignment.image_name && (
          <p className="text-xs text-destructive">
            Set a workspace image in Assignment Settings before uploading an
            evaluation.
          </p>
        )}

        {uploadResult && (
          <div
            className={`flex items-start gap-2 p-3 rounded-md text-sm ${
              uploadResult.type === "success"
                ? "bg-green-50 dark:bg-green-950/30 text-green-700 dark:text-green-400"
                : "bg-destructive/10 text-destructive"
            }`}
          >
            {uploadResult.type === "success" ? (
              <CheckCircle className="h-4 w-4 shrink-0 mt-0.5" />
            ) : (
              <XCircle className="h-4 w-4 shrink-0 mt-0.5" />
            )}
            <span>{uploadResult.message}</span>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

// ── Professor Submission Review (closed assignments) ──────────

function ReviewSection({
  assignmentId,
  imageName,
  onFocusSubmission,
}: {
  assignmentId: string
  imageName: string | null
  onFocusSubmission: (vmSubmissionId: string | null) => void
}) {
  const { showErrorToast, showSuccessToast } = useCustomToast()

  const [selectedStudent, setSelectedStudent] = useState<any | null>(null)
  const [review, setReview] = useState<{
    instanceId: string
    url: string
  } | null>(null)
  // Platform submission id (or "onclose") currently shown in the pod.
  const [mounted, setMounted] = useState<string | null>(null)
  const [phase, setPhase] = useState<"idle" | "switching" | "ready">("idle")
  const [iframeKey, setIframeKey] = useState(0)

  // expectRestart: a create/swap is in flight, so wait to observe the pod go
  // down and come back up before showing it (avoids flashing stale contents).
  const expectRestartRef = useRef(false)
  const sawDownRef = useRef(false)
  const restoredRef = useRef(false)

  const { data: students, isLoading: loadingStudents } = useQuery({
    queryKey: ["review-students", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/review/assignments/${assignmentId}/students`),
  })

  const { data: studentData, isLoading: loadingSubs } = useQuery({
    queryKey: ["review-subs", assignmentId, selectedStudent?.student_id],
    queryFn: () =>
      apiJson(
        `/api/v1/review/assignments/${assignmentId}/students/${selectedStudent.student_id}/submissions`,
      ),
    enabled: !!selectedStudent,
  })

  // Recover an existing review pod on mount/reload so the handle survives.
  const { data: existingPod } = useQuery({
    queryKey: ["review-pod", assignmentId],
    queryFn: () => apiJson(`/api/v1/review/assignments/${assignmentId}/pod`),
  })
  useEffect(() => {
    if (existingPod?.instance_id && !review && !restoredRef.current) {
      restoredRef.current = true
      expectRestartRef.current = false
      sawDownRef.current = false
      setReview({ instanceId: existingPod.instance_id, url: existingPod.url })
      setMounted(existingPod.mounted ?? null)
      setPhase("switching")
    }
  }, [existingPod, review])

  // Poll the review pod's status until it's ready (running, and — after a
  // create/swap — only once we've seen it restart).
  const { data: reviewDetail } = useQuery({
    queryKey: ["review-instance", review?.instanceId],
    queryFn: () => api(`/api/v1/workspaces/instances/${review!.instanceId}`),
    enabled: !!review && phase !== "ready",
    refetchInterval: 2000,
  })

  useEffect(() => {
    if (!review || phase === "ready") return
    const status = (reviewDetail as any)?.pod_status
    if (!status) return
    if (expectRestartRef.current) {
      if (status !== "Running") sawDownRef.current = true
      if (sawDownRef.current && status === "Running") {
        const t = setTimeout(() => {
          setIframeKey((k) => k + 1)
          setPhase("ready")
        }, 3000)
        return () => clearTimeout(t)
      }
    } else if (status === "Running") {
      const t = setTimeout(() => setPhase("ready"), 1500)
      return () => clearTimeout(t)
    }
  }, [reviewDetail, review, phase])

  const launchMutation = useMutation({
    mutationFn: async (vars: { submissionId: string }) => {
      const fd = new FormData()
      fd.append("submission_id", vars.submissionId)
      return api(
        `/api/v1/review/assignments/${assignmentId}/students/${selectedStudent.student_id}/launch`,
        { method: "POST", body: fd },
      )
    },
    onSuccess: (data: any, vars) => {
      expectRestartRef.current = true
      sawDownRef.current = false
      setMounted(data.mounted ?? vars.submissionId)
      setReview({ instanceId: data.instance_id, url: data.url })
      setPhase("switching")
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const startReview = (submissionId: string, vmId: string | null) => {
    onFocusSubmission(vmId)
    launchMutation.mutate({ submissionId })
  }

  const stopMutation = useMutation({
    mutationFn: async () => {
      if (!review) return
      return api(`/api/v1/workspaces/instances/${review.instanceId}`, {
        method: "DELETE",
      })
    },
    onSuccess: () => {
      setReview(null)
      setMounted(null)
      setPhase("idle")
      restoredRef.current = true // don't auto-restore the pod we just stopped
      showSuccessToast("Review workspace stopped")
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const pct = (p: number | null | undefined) =>
    p == null ? "—" : `${Math.round(p)}%`

  const busy = launchMutation.isPending || phase === "switching"

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg flex items-center gap-2">
          <UsersRound className="h-5 w-5" />
          Review Submissions
        </CardTitle>
        <CardDescription>
          Browse the students this assignment was visible to, pick a submission,
          and review its code in a workspace pod alongside the automatic grade.
          One review pod is reused per assignment — selecting another submission
          swaps its contents in place.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="grid gap-4 md:grid-cols-2">
          {/* Students */}
          <div className="rounded-lg border">
            <div className="border-b px-3 py-2 text-sm font-medium">
              Students
            </div>
            <div className="max-h-72 overflow-y-auto">
              {loadingStudents ? (
                <div className="p-3">
                  <Skeleton className="h-20" />
                </div>
              ) : (students as any[])?.length ? (
                (students as any[]).map((s) => (
                  <button
                    key={s.student_id}
                    type="button"
                    onClick={() => setSelectedStudent(s)}
                    className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-accent ${
                      selectedStudent?.student_id === s.student_id
                        ? "bg-accent"
                        : ""
                    }`}
                  >
                    <span className="flex flex-col">
                      <span className="font-medium">
                        {s.student_name || s.student_email}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {s.student_email}
                      </span>
                    </span>
                    <span className="text-xs text-muted-foreground whitespace-nowrap">
                      {s.submission_count} sub
                      {s.submission_count === 1 ? "" : "s"}
                      {s.best_percentage != null &&
                        ` · best ${pct(s.best_percentage)}`}
                    </span>
                  </button>
                ))
              ) : (
                <p className="p-3 text-sm text-muted-foreground">
                  No students have this assignment visible.
                </p>
              )}
            </div>
          </div>

          {/* Submissions of the selected student */}
          <div className="rounded-lg border">
            <div className="border-b px-3 py-2 text-sm font-medium">
              {selectedStudent
                ? `Submissions — ${
                    selectedStudent.student_name ||
                    selectedStudent.student_email
                  }`
                : "Submissions"}
            </div>
            <div className="max-h-72 overflow-y-auto">
              {!selectedStudent ? (
                <p className="p-3 text-sm text-muted-foreground">
                  Select a student to see their submission history.
                </p>
              ) : loadingSubs ? (
                <div className="p-3">
                  <Skeleton className="h-20" />
                </div>
              ) : (
                <>
                  {(studentData?.submissions as any[])?.length ? (
                    (studentData.submissions as any[]).map((sub) => {
                      const isCurrent = mounted === sub.id
                      return (
                        <div
                          key={sub.id}
                          className={`flex items-center justify-between gap-2 px-3 py-2 text-sm border-b last:border-b-0 ${
                            isCurrent ? "bg-primary/10" : ""
                          }`}
                        >
                          <span className="flex flex-col">
                            <span className="font-mono text-xs flex items-center gap-1.5">
                              {isCurrent && (
                                <span className="h-1.5 w-1.5 rounded-full bg-primary" />
                              )}
                              {sub.vm_submission_id}
                            </span>
                            <span className="text-xs text-muted-foreground">
                              {new Date(sub.submitted_at).toLocaleString()}
                              {sub.is_late && " · late"}
                            </span>
                          </span>
                          <span className="flex items-center gap-2 whitespace-nowrap">
                            <span className="text-xs">
                              {sub.status === "completed" &&
                              sub.earned_points != null
                                ? `${sub.earned_points}/${sub.total_points}`
                                : sub.status}
                            </span>
                            <LoadingButton
                              size="sm"
                              variant={isCurrent ? "secondary" : "outline"}
                              loading={busy}
                              disabled={
                                !imageName || busy || (isCurrent && phase === "ready")
                              }
                              onClick={() =>
                                startReview(sub.id, sub.vm_submission_id)
                              }
                            >
                              <Play className="mr-1 h-3 w-3" />
                              {isCurrent ? "Reviewing" : "Review"}
                            </LoadingButton>
                          </span>
                        </div>
                      )
                    })
                  ) : (
                    <p className="p-3 text-sm text-muted-foreground">
                      No submissions from this student.
                    </p>
                  )}
                  {studentData?.onclose && (
                    <div
                      className={`flex items-center justify-between gap-2 px-3 py-2 text-sm border-t ${
                        mounted === "onclose" ? "bg-primary/10" : "bg-muted/30"
                      }`}
                    >
                      <span className="flex flex-col">
                        <span className="text-xs font-medium flex items-center gap-1.5">
                          {mounted === "onclose" && (
                            <span className="h-1.5 w-1.5 rounded-full bg-primary" />
                          )}
                          Workspace at close
                        </span>
                        <span className="text-xs text-muted-foreground">
                          Captured when the assignment closed (ungraded)
                        </span>
                      </span>
                      <LoadingButton
                        size="sm"
                        variant={mounted === "onclose" ? "secondary" : "outline"}
                        loading={busy}
                        disabled={
                          !imageName ||
                          busy ||
                          (mounted === "onclose" && phase === "ready")
                        }
                        onClick={() => startReview("onclose", null)}
                      >
                        <Play className="mr-1 h-3 w-3" />
                        {mounted === "onclose" ? "Reviewing" : "Review"}
                      </LoadingButton>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        </div>

        {!imageName && (
          <p className="text-xs text-destructive">
            No workspace image configured — review pods cannot be launched.
          </p>
        )}

        {/* Active review pod */}
        {review && (
          <div className="flex flex-col gap-3 rounded-lg border p-3">
            <div className="flex items-center gap-3 flex-wrap">
              <span className="text-sm font-medium">
                {phase === "ready"
                  ? "Review workspace ready"
                  : "Switching submission…"}
              </span>
              {phase !== "ready" && (
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
              )}
              {phase === "ready" && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => window.open(review.url, "_blank")}
                >
                  <ExternalLink className="mr-2 h-4 w-4" />
                  Open in New Tab
                </Button>
              )}
              <LoadingButton
                variant="destructive"
                size="sm"
                onClick={() => stopMutation.mutate()}
                loading={stopMutation.isPending}
              >
                <Square className="mr-2 h-3 w-3" />
                Stop
              </LoadingButton>
            </div>
            {phase === "ready" ? (
              <div className="rounded-lg border overflow-hidden">
                <iframe
                  key={iframeKey}
                  src={review.url}
                  className="w-full border-0"
                  style={{ height: "70vh" }}
                  allow="clipboard-read; clipboard-write"
                  title="Review Workspace"
                />
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center gap-3 py-12 rounded-lg border border-dashed">
                <Loader2 className="h-7 w-7 animate-spin text-primary" />
                <p className="text-sm text-muted-foreground">
                  Loading the selected submission into the review workspace…
                </p>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

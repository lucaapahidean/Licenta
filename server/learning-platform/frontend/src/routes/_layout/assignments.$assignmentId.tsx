import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import {
  CheckCircle,
  ExternalLink,
  Loader2,
  Pencil,
  Play,
  Send,
  Square,
  Upload,
  UsersRound,
  XCircle,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { OpenAPI } from "@/client"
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
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { MossSection } from "@/components/Assignments/MossSection"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"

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

// ── Main component ────────────────────────────────────────────

function AssignmentDetail() {
  const { assignmentId } = Route.useParams()
  const { user } = useAuth()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const qc = useQueryClient()

  const isStudent = user?.role === "student"
  const isProfessor = user?.role === "professor" || user?.role === "admin"

  // ── Queries ───────────────────────────────────────────────

  const { data: assignment, isLoading } = useQuery({
    queryKey: ["assignment", assignmentId],
    queryFn: () => apiJson(`/api/v1/assignments/${assignmentId}`),
  })

  const { data: submissions } = useQuery({
    queryKey: ["submissions", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/submissions/?assignment_id=${assignmentId}`),
    refetchInterval: 10000,
  })

  const { data: instances } = useQuery({
    queryKey: ["my-instances"],
    queryFn: () => api("/api/v1/workspaces/instances"),
    enabled: isStudent,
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
      return api("/api/v1/workspaces/instances", { method: "POST", body: fd })
    },
    onSuccess: (data) => {
      setLaunchedInstanceId(data.instance_id)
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

  const refreshMutation = useMutation({
    mutationFn: (subId: string) =>
      apiJson(`/api/v1/submissions/${subId}/refresh`, { method: "POST" }),
    onSuccess: () =>
      qc.invalidateQueries({ queryKey: ["submissions", assignmentId] }),
  })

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

  // ── Render ────────────────────────────────────────────────

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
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

      {/* Student: Workspace Area */}
      {isStudent &&
        assignment.status === "published" &&
        assignment.image_name && (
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
      {submissions?.data && submissions.data.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-lg">
              {isProfessor ? "All Submissions" : "Your Submissions"}
            </CardTitle>
            <CardDescription>{submissions.count} submission(s)</CardDescription>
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
                {submissions.data.map((sub: any) => (
                  <TableRow key={sub.id}>
                    <TableCell className="font-mono text-xs">
                      {sub.vm_submission_id}
                    </TableCell>
                    {isProfessor && (
                      <TableCell className="font-mono text-xs">
                        {sub.student_id?.slice(0, 8)}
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
                      {(sub.status === "pending" ||
                        sub.status === "running") && (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => refreshMutation.mutate(sub.id)}
                          disabled={refreshMutation.isPending}
                        >
                          <Loader2
                            className={`h-3 w-3 ${refreshMutation.isPending ? "animate-spin" : ""}`}
                          />
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </div>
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

  // Fetch enrolled groups for this course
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
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const [editOpen, setEditOpen] = useState(false)
  const [editImage, setEditImage] = useState(assignment.image_name || "")
  const [editDeadline, setEditDeadline] = useState(
    assignment.deadline ? toLocalDatetimeString(assignment.deadline) : "",
  )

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
              <span className="text-sm text-muted-foreground">
                Workspace Image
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
          </div>
        </CardContent>
      </Card>

      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit Assignment</DialogTitle>
            <DialogDescription>
              Update workspace image and deadline.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-4">
            <div className="grid gap-2">
              <Label>Workspace Image</Label>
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
                            : "No images available — build one first"}
                        </p>
                      )}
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
          </div>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Cancel</Button>
            </DialogClose>
            <LoadingButton
              onClick={() => updateMutation.mutate()}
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
        <CardTitle className="text-base">Evaluation Bundle</CardTitle>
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

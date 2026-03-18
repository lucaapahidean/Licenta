import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import {
  CheckCircle,
  ExternalLink,
  Loader2,
  Play,
  Send,
  Square,
  Upload,
  XCircle,
} from "lucide-react"
import { useRef, useState } from "react"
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
import { Input } from "@/components/ui/input"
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
    refetchInterval: 10000, // poll every 10s to catch evaluation completions
  })

  const { data: instances } = useQuery({
    queryKey: ["my-instances"],
    queryFn: () => api("/api/v1/workspaces/instances"),
    enabled: isStudent,
  })

  // ── Instance state ────────────────────────────────────────

  const [activeInstance, setActiveInstance] = useState<{
    id: string
    url: string
  } | null>(null)

  // Check if student already has a running instance
  const existingInstance = instances?.find?.((i: any) => i.status === "Running")

  // Fetch full instance details (including URL) when a running instance exists
  const { data: instanceDetail } = useQuery({
    queryKey: ["instance-detail", existingInstance?.instance_id],
    queryFn: () =>
      api(`/api/v1/workspaces/instances/${existingInstance!.instance_id}`),
    enabled: !!existingInstance && !activeInstance,
  })

  const effectiveInstance =
    activeInstance ||
    (existingInstance
      ? {
          id: existingInstance.instance_id,
          url: instanceDetail?.url || "",
        }
      : null)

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
      setActiveInstance({ id: data.instance_id, url: data.url })
      showSuccessToast("Workspace launched — it may take a minute to start")
      qc.invalidateQueries({ queryKey: ["my-instances"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const submitMutation = useMutation({
    mutationFn: async () => {
      if (!effectiveInstance) throw new Error("No active workspace instance")
      const fd = new FormData()
      fd.append("assignment_id", assignmentId)
      fd.append("instance_id", effectiveInstance.id)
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
      if (!effectiveInstance) return
      return api(`/api/v1/workspaces/instances/${effectiveInstance.id}`, {
        method: "DELETE",
      })
    },
    onSuccess: () => {
      setActiveInstance(null)
      showSuccessToast("Workspace stopped")
      qc.invalidateQueries({ queryKey: ["my-instances"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const publishMutation = useMutation({
    mutationFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/publish`, {
        method: "POST",
      }),
    onSuccess: () => {
      showSuccessToast("Assignment published — students notified")
      qc.invalidateQueries({ queryKey: ["assignment", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const closeMutation = useMutation({
    mutationFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/close`, { method: "POST" }),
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
            {assignment.max_points} points
            {assignment.deadline && (
              <span className="ml-3">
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
            <LoadingButton
              size="sm"
              onClick={() => publishMutation.mutate()}
              loading={publishMutation.isPending}
            >
              Publish
            </LoadingButton>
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

      {/* Description */}
      {assignment.description && (
        <Card>
          <CardContent className="pt-6 whitespace-pre-wrap">
            {assignment.description}
          </CardContent>
        </Card>
      )}

      {/* Professor: Evaluation Bundle Upload */}
      {isProfessor && <EvalUploadCard assignment={assignment} />}

      {/* Professor: Image info */}
      {isProfessor && assignment.image_name && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">Workspace Image</CardTitle>
          </CardHeader>
          <CardContent>
            <Badge variant="outline">{assignment.image_name}</Badge>
            {assignment.evaluation_uploaded && (
              <Badge variant="default" className="ml-2">
                Evaluation ready
              </Badge>
            )}
            {!assignment.evaluation_uploaded && (
              <Badge variant="destructive" className="ml-2">
                No evaluation
              </Badge>
            )}
          </CardContent>
        </Card>
      )}

      {/* Student: Workspace Area */}
      {isStudent &&
        assignment.status === "published" &&
        assignment.image_name && (
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Workspace</CardTitle>
              <CardDescription>
                {effectiveInstance
                  ? "Your development environment is running."
                  : "Launch the development environment to work on this assignment."}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="flex items-center gap-3 flex-wrap">
                {!effectiveInstance ? (
                  <LoadingButton
                    onClick={() => launchMutation.mutate()}
                    loading={launchMutation.isPending}
                  >
                    <Play className="mr-2 h-4 w-4" />
                    Launch Workspace
                  </LoadingButton>
                ) : (
                  <>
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
                      onClick={() =>
                        window.open(effectiveInstance.url, "_blank")
                      }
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
                  </>
                )}
              </div>

              {effectiveInstance?.url && (
                <div className="rounded-lg border overflow-hidden">
                  <iframe
                    src={effectiveInstance.url}
                    className="w-full border-0"
                    style={{ height: "70vh" }}
                    allow="clipboard-read; clipboard-write"
                    title="VS Code Workspace"
                  />
                </div>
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

function EvalUploadCard({ assignment }: { assignment: any }) {
  const fileRef = useRef<HTMLInputElement>(null)
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const qc = useQueryClient()

  const uploadMutation = useMutation({
    mutationFn: async () => {
      const file = fileRef.current?.files?.[0]
      if (!file) throw new Error("Select an evaluation bundle (.tar.gz)")
      const fd = new FormData()
      fd.append("bundle", file)
      return fetch(
        `${OpenAPI.BASE}/api/v1/assignments/${assignment.id}/evaluation/`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${localStorage.getItem("access_token")}`,
          },
          body: fd,
        },
      ).then(async (r) => {
        if (!r.ok) {
          const b = await r.json().catch(() => ({}))
          throw new Error(b.detail || "Upload failed")
        }
        return r.json()
      })
    },
    onSuccess: (data) => {
      showSuccessToast(
        `Evaluation uploaded: ${data.stages} stages, ${data.total_points} points`,
      )
      qc.invalidateQueries({ queryKey: ["assignment", assignment.id] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Evaluation Bundle</CardTitle>
        <CardDescription>
          Upload a .tar.gz containing pipeline.json, tests/, and scripts/. The
          bundle will be stored in the vscode-manager.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {assignment.evaluation_uploaded ? (
          <div className="flex items-center gap-3">
            <Badge variant="default">
              <CheckCircle className="mr-1 h-3 w-3" />
              Uploaded
            </Badge>
            {assignment.pipeline_config && (
              <span className="text-sm text-muted-foreground">
                {assignment.pipeline_config.stages} stages,{" "}
                {assignment.pipeline_config.total_points} points
              </span>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground mb-3">
            No evaluation bundle uploaded yet.
          </p>
        )}
        <div className="flex items-center gap-3 mt-3">
          <Input
            ref={fileRef}
            type="file"
            accept=".tar.gz,.tgz"
            className="max-w-xs"
          />
          <LoadingButton
            size="sm"
            variant="outline"
            onClick={() => uploadMutation.mutate()}
            loading={uploadMutation.isPending}
            disabled={!assignment.image_name}
          >
            <Upload className="mr-2 h-4 w-4" />
            {assignment.evaluation_uploaded ? "Re-upload" : "Upload"}
          </LoadingButton>
        </div>
        {!assignment.image_name && (
          <p className="text-xs text-destructive mt-2">
            Set a workspace image on this assignment before uploading an
            evaluation.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

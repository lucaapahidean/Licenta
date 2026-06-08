import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import {
  CheckCircle,
  ChevronDown,
  ChevronUp,
  FileCode,
  Hammer,
  Loader2,
  Plus,
  Server,
  Square,
  Trash2,
  XCircle,
} from "lucide-react"
import { useMemo, useRef, useState } from "react"
import { OpenAPI } from "@/client"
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
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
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

export const Route = createFileRoute("/_layout/workspaces")({
  component: WorkspacesPage,
})

const api = (path: string, opts?: RequestInit) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    ...opts,
    headers: {
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
      ...opts?.headers,
    },
  }).then(async (r) => {
    if (!r.ok) {
      const b = await r.json().catch(() => ({}))
      throw new Error(b.detail || `Request failed: ${r.status}`)
    }
    return r.json()
  })

function WorkspacesPage() {
  const { user } = useAuth()
  const isProfessor = user?.role === "professor" || user?.role === "admin"

  return (
    <div className="flex flex-col gap-8">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Workspaces</h1>
        <p className="text-muted-foreground mt-1">
          Manage devcontainer images and running VS Code instances.
        </p>
      </div>

      {isProfessor && <BuildSection />}
      {isProfessor && <ImageSection />}
      <InstanceSection />
    </div>
  )
}

// ── Build Status Section ──────────────────────────────────────

function BuildSection() {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const fileRef = useRef<HTMLInputElement>(null)
  const [imageName, setImageName] = useState("")

  // Poll builds — fast when there are active builds, slow otherwise
  const { data: builds } = useQuery({
    queryKey: ["workspace-builds"],
    queryFn: () => api("/api/v1/workspaces/builds"),
    refetchInterval: (query) => {
      const data = query.state.data as any[] | undefined
      const hasActive = data?.some(
        (b: any) => b.status === "Running" || b.status === "Pending",
      )
      return hasActive ? 3000 : 30000
    },
  })

  // When a build completes, refresh the images list
  const prevBuildsRef = useRef<Record<string, string>>({})
  if (builds) {
    const currentMap: Record<string, string> = {}
    for (const b of builds as any[]) {
      currentMap[b.job_name] = b.status
      const prev = prevBuildsRef.current[b.job_name]
      if (prev && prev !== b.status && b.status === "Completed") {
        qc.invalidateQueries({ queryKey: ["workspace-images"] })
        showSuccessToast(`Image "${b.image_name}" built successfully`)
      }
      if (prev && prev !== b.status && b.status === "Failed") {
        showErrorToast(`Build "${b.image_name}" failed`)
      }
    }
    prevBuildsRef.current = currentMap
  }

  const activeBuilds = (builds as any[] | undefined)?.filter(
    (b: any) => b.status === "Running" || b.status === "Pending",
  )
  const recentBuilds = (builds as any[] | undefined)?.filter(
    (b: any) => b.status === "Completed" || b.status === "Failed",
  )

  const buildMutation = useMutation({
    mutationFn: async () => {
      const file = fileRef.current?.files?.[0]
      if (!file) throw new Error("Select a workspace .tar.gz file")
      if (!imageName.trim()) throw new Error("Enter an image name")
      const fd = new FormData()
      fd.append("workspace", file)
      fd.append("name", imageName.trim())
      return api("/api/v1/workspaces/images/build", {
        method: "POST",
        body: fd,
      })
    },
    onSuccess: (data) => {
      showSuccessToast(`Build started: ${data.job || data.image_name}`)
      setImageName("")
      if (fileRef.current) fileRef.current.value = ""
      // Start polling builds immediately
      qc.invalidateQueries({ queryKey: ["workspace-builds"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <Hammer className="h-5 w-5" />
          <span className="flex items-center gap-1.5">
            Build Image
            <InfoTooltip>
              Package a .devcontainer project (compiler, tools, starter files)
              into a workspace image. Students open this image as a ready-to-use
              VS Code environment when they work on an assignment.
            </InfoTooltip>
          </span>
        </CardTitle>
        <CardDescription>
          Build workspace images from .devcontainer projects. Students launch
          instances from these.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        {/* Build form */}
        <div className="flex items-end gap-3 flex-wrap">
          <div className="flex flex-col gap-1.5">
            <Label>Workspace archive (.tar.gz)</Label>
            <Input
              ref={fileRef}
              type="file"
              accept=".tar.gz,.tgz"
              className="max-w-xs"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label>Image name</Label>
            <Input
              placeholder="e.g. c-basics"
              value={imageName}
              onChange={(e) => {
                const cleaned = e.target.value
                  .toLowerCase()
                  .replace(/[^a-z0-9-]/g, "-")
                  .replace(/^-+/, "")
                setImageName(cleaned)
              }}
              className="w-48"
            />
          </div>
          <LoadingButton
            onClick={() => buildMutation.mutate()}
            loading={buildMutation.isPending}
          >
            <Plus className="mr-2 h-4 w-4" /> Build Image
          </LoadingButton>
        </div>

        {/* Active builds */}
        {activeBuilds && activeBuilds.length > 0 && (
          <div className="flex flex-col gap-3">
            <h3 className="text-sm font-medium text-muted-foreground">
              Active Builds
            </h3>
            {activeBuilds.map((build: any) => (
              <BuildJobCard key={build.job_name} build={build} />
            ))}
          </div>
        )}

        {/* Recent builds (last 5) */}
        {recentBuilds && recentBuilds.length > 0 && (
          <div className="flex flex-col gap-3">
            <h3 className="text-sm font-medium text-muted-foreground">
              Recent Builds
            </h3>
            {recentBuilds.slice(0, 5).map((build: any) => (
              <BuildJobCard key={build.job_name} build={build} />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

// ── Build Job Card ─────────────────────────────────────────────

function BuildJobCard({ build }: { build: any }) {
  const [showLogs, setShowLogs] = useState(false)

  const { data: logsData, isLoading: logsLoading } = useQuery({
    queryKey: ["build-logs", build.job_name],
    queryFn: () =>
      api(`/api/v1/workspaces/builds/${build.job_name}/logs?lines=80`),
    enabled: showLogs,
    refetchInterval: build.status === "Running" ? 5000 : false,
  })

  const statusConfig: Record<
    string,
    {
      icon: React.ReactNode
      badge: "default" | "secondary" | "destructive" | "outline"
      label: string
    }
  > = {
    Pending: {
      icon: <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />,
      badge: "outline",
      label: "Pending",
    },
    Running: {
      icon: <Loader2 className="h-4 w-4 animate-spin text-blue-500" />,
      badge: "default",
      label: "Building",
    },
    Completed: {
      icon: <CheckCircle className="h-4 w-4 text-green-500" />,
      badge: "secondary",
      label: "Completed",
    },
    Failed: {
      icon: <XCircle className="h-4 w-4 text-destructive" />,
      badge: "destructive",
      label: "Failed",
    },
  }

  const config = statusConfig[build.status] || statusConfig.Pending

  return (
    <div className="rounded-lg border p-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          {config.icon}
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium">{build.image_name}</span>
              <Badge variant={config.badge} className="text-xs">
                {config.label}
              </Badge>
            </div>
            <div className="flex items-center gap-2 mt-0.5">
              <span className="text-xs text-muted-foreground font-mono">
                {build.job_name}
              </span>
              <span className="text-xs text-muted-foreground">
                {build.created_at}
              </span>
            </div>
          </div>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setShowLogs(!showLogs)}
          className="text-xs"
        >
          {showLogs ? (
            <>
              <ChevronUp className="mr-1 h-3 w-3" /> Hide Logs
            </>
          ) : (
            <>
              <ChevronDown className="mr-1 h-3 w-3" /> View Logs
            </>
          )}
        </Button>
      </div>

      {/* Build progress bar for running builds */}
      {build.status === "Running" && (
        <div className="mt-3 h-1.5 w-full rounded-full bg-muted overflow-hidden">
          <div className="h-full bg-primary rounded-full animate-pulse w-2/3 transition-all duration-1000" />
        </div>
      )}

      {/* Logs panel */}
      {showLogs && (
        <div className="mt-3 rounded-md bg-muted/50 border">
          {logsLoading ? (
            <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Loading logs...
            </div>
          ) : logsData?.logs ? (
            <pre className="p-3 text-xs font-mono overflow-x-auto max-h-64 overflow-y-auto whitespace-pre-wrap break-all leading-relaxed">
              {logsData.logs}
            </pre>
          ) : (
            <div className="py-6 text-center text-sm text-muted-foreground">
              No logs available yet. The build container may still be starting.
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Image Management ──────────────────────────────────────────

function ImageSection() {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const { data: images, isLoading } = useQuery({
    queryKey: ["workspace-images"],
    queryFn: () => api("/api/v1/workspaces/images"),
  })

  const deleteMutation = useMutation({
    mutationFn: (name: string) =>
      api(`/api/v1/workspaces/images/${name}`, { method: "DELETE" }),
    onSuccess: () => {
      showSuccessToast("Image deleted")
      qc.invalidateQueries({ queryKey: ["workspace-images"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <FileCode className="h-5 w-5" />
          <span className="flex items-center gap-1.5">
            Registry Images
            <InfoTooltip>
              The registry is the catalog of workspace images that have been
              built. Each image listed here can be attached to an assignment so
              students open the same environment in VS Code.
            </InfoTooltip>
          </span>
        </CardTitle>
        <CardDescription>
          Images available in the registry. Students launch instances from
          these.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <div className="flex items-center gap-2 text-muted-foreground py-4">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading images...
          </div>
        ) : images && (images as any[]).length > 0 ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Image Name</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(images as any[]).map((img: any) => (
                <TableRow key={img.image_name}>
                  <TableCell className="font-medium">
                    {img.image_name}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive"
                      onClick={() => deleteMutation.mutate(img.image_name)}
                      disabled={deleteMutation.isPending}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <p className="text-sm text-muted-foreground py-2">
            No images in registry. Build one from a workspace archive above.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

// ── Instance Management ───────────────────────────────────────

function InstanceSection() {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const { data: instances, isLoading } = useQuery({
    queryKey: ["all-instances"],
    queryFn: () => api("/api/v1/workspaces/instances"),
    refetchInterval: 15000,
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      api(`/api/v1/workspaces/instances/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      showSuccessToast("Instance deleted")
      qc.invalidateQueries({ queryKey: ["all-instances"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const groupedInstances = useMemo(() => {
    const list = (instances as any[] | undefined) ?? []
    const groups = new Map<string, any[]>()
    for (const inst of list) {
      const key = inst.image_name || "unknown"
      const bucket = groups.get(key)
      if (bucket) {
        bucket.push(inst)
      } else {
        groups.set(key, [inst])
      }
    }
    return Array.from(groups.entries())
      .map(([image, items]) => ({ image, items }))
      .sort((a, b) => a.image.localeCompare(b.image))
  }, [instances])

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <Server className="h-5 w-5" /> Running Instances
        </CardTitle>
        <CardDescription>
          Active VS Code Server pods, grouped by the image they run on. Students
          launch these from assignments.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <div className="flex items-center gap-2 text-muted-foreground py-4">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading instances...
          </div>
        ) : groupedInstances.length > 0 ? (
          <div className="flex flex-col gap-6">
            {groupedInstances.map(({ image, items }) => (
              <div key={image} className="flex flex-col gap-2">
                <div className="flex items-center gap-2">
                  <FileCode className="h-4 w-4 text-muted-foreground" />
                  <span className="text-sm font-medium">
                    {image === "unknown" ? (
                      <span className="text-muted-foreground italic">
                        Unknown image
                      </span>
                    ) : (
                      image
                    )}
                  </span>
                  <Badge variant="outline" className="text-xs">
                    {items.length} instance{items.length !== 1 ? "s" : ""}
                  </Badge>
                </div>
                <div className="rounded-md border">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Instance ID</TableHead>
                        <TableHead>User</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Created</TableHead>
                        <TableHead />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {items.map((inst: any) => (
                        <TableRow key={inst.instance_id}>
                          <TableCell className="font-mono text-xs">
                            {inst.instance_id}
                          </TableCell>
                          <TableCell>{inst.user_id}</TableCell>
                          <TableCell>
                            <Badge
                              variant={
                                inst.status === "Running"
                                  ? "default"
                                  : "secondary"
                              }
                            >
                              {inst.status}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-sm text-muted-foreground">
                            {inst.created_at
                              ? new Date(inst.created_at).toLocaleString()
                              : "—"}
                          </TableCell>
                          <TableCell className="text-right">
                            <div className="flex items-center justify-end gap-2">
                              {inst.url && (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() =>
                                    window.open(inst.url, "_blank")
                                  }
                                >
                                  Open
                                </Button>
                              )}
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-destructive"
                                onClick={() =>
                                  deleteMutation.mutate(inst.instance_id)
                                }
                                disabled={deleteMutation.isPending}
                              >
                                <Square className="h-3.5 w-3.5" />
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground py-2">
            No running instances.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

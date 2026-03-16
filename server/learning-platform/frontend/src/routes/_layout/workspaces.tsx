import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import { FileCode, Loader2, Plus, Server, Square, Trash2 } from "lucide-react"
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

      {isProfessor && <ImageSection />}
      <InstanceSection />
    </div>
  )
}

// ── Image Management ──────────────────────────────────────────

function ImageSection() {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const fileRef = useRef<HTMLInputElement>(null)
  const [imageName, setImageName] = useState("")

  const { data: images, isLoading } = useQuery({
    queryKey: ["workspace-images"],
    queryFn: () => api("/api/v1/workspaces/images"),
  })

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
      qc.invalidateQueries({ queryKey: ["workspace-images"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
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
          <FileCode className="h-5 w-5" /> Devcontainer Images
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
              onChange={(e) => setImageName(e.target.value)}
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

        {/* Image list */}
        {isLoading ? (
          <div className="flex items-center gap-2 text-muted-foreground py-4">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading images...
          </div>
        ) : images && images.length > 0 ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Image Name</TableHead>
                <TableHead>Tags</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {images.map((img: any) => (
                <TableRow key={img.image_name}>
                  <TableCell className="font-medium">
                    {img.image_name}
                  </TableCell>
                  <TableCell>
                    {(img.tags || []).map((t: string) => (
                      <Badge key={t} variant="outline" className="mr-1">
                        {t}
                      </Badge>
                    ))}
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
            No images in registry. Build one from a workspace directory.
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

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <Server className="h-5 w-5" /> Running Instances
        </CardTitle>
        <CardDescription>
          Active VS Code Server pods. Students launch these from assignments.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <div className="flex items-center gap-2 text-muted-foreground py-4">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading instances...
          </div>
        ) : instances && instances.length > 0 ? (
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
              {instances.map((inst: any) => (
                <TableRow key={inst.instance_id}>
                  <TableCell className="font-mono text-xs">
                    {inst.instance_id}
                  </TableCell>
                  <TableCell>{inst.user_id}</TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        inst.status === "Running" ? "default" : "secondary"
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
                          onClick={() => window.open(inst.url, "_blank")}
                        >
                          Open
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-destructive"
                        onClick={() => deleteMutation.mutate(inst.instance_id)}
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
        ) : (
          <p className="text-sm text-muted-foreground py-2">
            No running instances.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

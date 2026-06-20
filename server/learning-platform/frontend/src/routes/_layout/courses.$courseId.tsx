import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { Hammer, Plus, Trash2, UsersRound } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { OpenAPI } from "@/client"
import { InfoTooltip } from "@/components/Common/InfoTooltip"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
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
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"

export const Route = createFileRoute("/_layout/courses/$courseId")({
  component: CourseDetail,
})

const apiFetch = (path: string, opts?: RequestInit) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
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

function CourseDetail() {
  const { courseId } = Route.useParams()
  const { user } = useAuth()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const isAdmin = user?.role === "admin"
  const isProfOrAdmin = user?.role === "professor" || user?.role === "admin"

  const { data: course, isLoading } = useQuery({
    queryKey: ["course", courseId],
    queryFn: () => apiFetch(`/api/v1/courses/${courseId}`),
  })

  const { data: assignments } = useQuery({
    queryKey: ["assignments", "course", courseId],
    queryFn: () => apiFetch(`/api/v1/assignments/?course_id=${courseId}`),
  })

  // Enrollments are now group-based; professors can view, admins can modify
  const { data: enrollments } = useQuery({
    queryKey: ["enrollments", courseId],
    queryFn: () => apiFetch(`/api/v1/courses/${courseId}/enrollments/`),
    enabled: isProfOrAdmin,
  })

  // ── Create Assignment Dialog ──────────────────────────────
  const [createOpen, setCreateOpen] = useState(false)
  const [newTitle, setNewTitle] = useState("")
  const [newDesc, setNewDesc] = useState("")
  const [newImage, setNewImage] = useState("")
  const [imageSearch, setImageSearch] = useState("")
  const [imageDropdownOpen, setImageDropdownOpen] = useState(false)
  const comboboxRef = useRef<HTMLDivElement>(null)
  const [newDeadline, setNewDeadline] = useState("")
  const [newInternetAllowed, setNewInternetAllowed] = useState(true)
  const [newSharedDirAllowed, setNewSharedDirAllowed] = useState(true)

  const { data: availableImages } = useQuery({
    queryKey: ["workspace-images"],
    queryFn: () => apiFetch("/api/v1/workspaces/images"),
    enabled: createOpen && isProfOrAdmin,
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

  const createAssignment = useMutation({
    mutationFn: () =>
      apiFetch("/api/v1/assignments/", {
        method: "POST",
        body: JSON.stringify({
          title: newTitle,
          description: newDesc || undefined,
          course_id: courseId,
          image_name: newImage || undefined,
          internet_allowed: newInternetAllowed,
          shared_dir_allowed: newSharedDirAllowed,
          deadline: newDeadline
            ? new Date(newDeadline).toISOString()
            : undefined,
        }),
      }),
    onSuccess: () => {
      showSuccessToast("Assignment created")
      setCreateOpen(false)
      setNewTitle("")
      setNewDesc("")
      setNewImage("")
      setImageSearch("")
      setImageDropdownOpen(false)
      setNewDeadline("")
      setNewInternetAllowed(true)
      setNewSharedDirAllowed(true)
      queryClient.invalidateQueries({
        queryKey: ["assignments", "course", courseId],
      })
    },
    onError: (err: Error) => showErrorToast(err.message),
  })

  // ── Unenroll group (admin only) ───────────────────────────
  const unenrollMutation = useMutation({
    mutationFn: (groupId: string) =>
      apiFetch(`/api/v1/courses/${courseId}/enrollments/${groupId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      showSuccessToast("Group unenrolled")
      queryClient.invalidateQueries({ queryKey: ["enrollments", courseId] })
    },
    onError: (err: Error) => showErrorToast(err.message),
  })

  if (isLoading) {
    return <Skeleton className="h-64 rounded-xl" />
  }

  if (!course) {
    return (
      <div className="text-center py-12 text-muted-foreground">
        Course not found.
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-8">
      {/* Course Header */}
      <div>
        <div className="flex items-center gap-3 mb-1">
          <Badge variant="secondary">{course.code}</Badge>
          <span className="text-sm text-muted-foreground">
            {course.academic_year} &middot; Semester {course.semester}
          </span>
        </div>
        <h1 className="text-2xl font-bold tracking-tight">{course.name}</h1>
        {course.description && (
          <p className="text-muted-foreground mt-2">{course.description}</p>
        )}
      </div>

      {/* Assignments */}
      <div>
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-xl font-semibold">Assignments</h2>
          {isProfOrAdmin && (
            <Dialog open={createOpen} onOpenChange={setCreateOpen}>
              <DialogTrigger asChild>
                <Button size="sm">
                  <Plus className="mr-2 h-4 w-4" />
                  New Assignment
                </Button>
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Create Assignment</DialogTitle>
                  <DialogDescription>
                    Create a new assignment for {course.name}.
                  </DialogDescription>
                </DialogHeader>
                <div className="grid gap-4 py-4">
                  <div className="grid gap-2">
                    <Label>Title</Label>
                    <Input
                      value={newTitle}
                      onChange={(e) => setNewTitle(e.target.value)}
                      placeholder="Array Sum"
                    />
                  </div>
                  <div className="grid gap-2">
                    <Label>Description</Label>
                    <Input
                      value={newDesc}
                      onChange={(e) => setNewDesc(e.target.value)}
                      placeholder="Read N integers..."
                    />
                  </div>
                  <div className="grid gap-2">
                    <Label className="flex items-center gap-1.5">
                      Workspace Image
                      <InfoTooltip>
                        A preconfigured coding environment (compiler, tools,
                        starter files) that students open in VS Code when they
                        work on this assignment.
                      </InfoTooltip>
                    </Label>
                    <div className="relative" ref={comboboxRef}>
                      <Input
                        placeholder="Search images..."
                        value={newImage ? newImage : imageSearch}
                        onChange={(e) => {
                          setImageSearch(e.target.value)
                          setNewImage("")
                          setImageDropdownOpen(true)
                        }}
                        onFocus={() => setImageDropdownOpen(true)}
                        className={newImage ? "pr-8" : ""}
                      />
                      {newImage && (
                        <button
                          type="button"
                          className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground text-sm"
                          onClick={() => {
                            setNewImage("")
                            setImageSearch("")
                          }}
                        >
                          ✕
                        </button>
                      )}
                      {imageDropdownOpen && !newImage && (
                        <div className="absolute z-50 mt-1 w-full rounded-md border bg-popover shadow-md">
                          <div className="max-h-48 overflow-y-auto p-1">
                            {filteredImages.length > 0 ? (
                              filteredImages.map((img: any) => (
                                <button
                                  key={img.image_name}
                                  type="button"
                                  className="flex w-full items-center rounded-sm px-2 py-1.5 text-sm hover:bg-accent hover:text-accent-foreground cursor-default"
                                  onClick={() => {
                                    setNewImage(img.image_name)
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
                                setCreateOpen(false)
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
                    <Input
                      type="datetime-local"
                      value={newDeadline}
                      onChange={(e) => setNewDeadline(e.target.value)}
                    />
                  </div>
                  <div className="flex items-start gap-2">
                    <Checkbox
                      id="new-internet-allowed"
                      checked={newInternetAllowed}
                      onCheckedChange={(v) =>
                        setNewInternetAllowed(v === true)
                      }
                      className="mt-0.5"
                    />
                    <div className="grid gap-1 leading-none">
                      <Label
                        htmlFor="new-internet-allowed"
                        className="flex items-center gap-1.5"
                      >
                        Allow internet access
                        <InfoTooltip>
                          When enabled, student workspaces for this assignment
                          can reach the internet (install packages, extensions,
                          etc.). Disable to restrict workspaces to in-cluster
                          resources only.
                        </InfoTooltip>
                      </Label>
                    </div>
                  </div>
                  <div className="flex items-start gap-2">
                    <Checkbox
                      id="new-shared-dir-allowed"
                      checked={newSharedDirAllowed}
                      onCheckedChange={(v) =>
                        setNewSharedDirAllowed(v === true)
                      }
                      className="mt-0.5"
                    />
                    <div className="grid gap-1 leading-none">
                      <Label
                        htmlFor="new-shared-dir-allowed"
                        className="flex items-center gap-1.5"
                      >
                        Allow shared directory
                        <InfoTooltip>
                          When enabled, each student's workspace mounts their
                          personal shared directory — scratch space carried
                          across their pods and assignments. Disable to give
                          this assignment an isolated workspace with no shared
                          storage.
                        </InfoTooltip>
                      </Label>
                    </div>
                  </div>
                </div>
                <DialogFooter>
                  <DialogClose asChild>
                    <Button variant="outline">Cancel</Button>
                  </DialogClose>
                  <LoadingButton
                    onClick={() => createAssignment.mutate()}
                    loading={createAssignment.isPending}
                    disabled={!newTitle}
                  >
                    Create
                  </LoadingButton>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          )}
        </div>

        {assignments?.data?.length === 0 ? (
          <Card>
            <CardContent className="py-8 text-center text-muted-foreground">
              No assignments yet.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-3">
            {assignments?.data?.map((a: any) => (
              <Link
                key={a.id}
                to="/assignments/$assignmentId"
                params={{ assignmentId: a.id }}
              >
                <Card className="hover:border-primary/50 transition-colors cursor-pointer">
                  <CardHeader className="py-4">
                    <div className="flex items-center justify-between">
                      <CardTitle className="text-base">{a.title}</CardTitle>
                      <div className="flex items-center gap-2">
                        <Badge
                          variant={
                            a.status === "published" ? "default" : "outline"
                          }
                        >
                          {a.status}
                        </Badge>
                        {a.evaluation_uploaded && (
                          <span className="text-sm text-muted-foreground">
                            {a.max_points} pts
                          </span>
                        )}
                      </div>
                    </div>
                  </CardHeader>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </div>

      {/* Enrolled Groups — visible to professors and admins */}
      {isProfOrAdmin && (
        <div>
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-semibold">
              Enrolled Groups ({enrollments?.length || 0})
            </h2>
            {isAdmin && (
              <EnrollGroupsDialog
                courseId={courseId}
                enrolledGroupIds={(enrollments || []).map(
                  (e: any) => e.group_id,
                )}
              />
            )}
          </div>
          {!enrollments || enrollments.length === 0 ? (
            <Card>
              <CardContent className="py-8 text-center text-muted-foreground">
                {isAdmin
                  ? 'No groups enrolled yet. Click "Enroll Groups" above to add them.'
                  : "No groups enrolled yet. An administrator must enroll groups."}
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-2">
              {enrollments.map((e: any) => (
                <div
                  key={e.id}
                  className="flex items-center justify-between p-3 rounded-lg border"
                >
                  <div className="flex items-center gap-3">
                    <UsersRound className="h-4 w-4 text-muted-foreground" />
                    <div className="flex flex-col">
                      <span className="text-sm font-medium">
                        {e.group_name}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {e.member_count} member
                        {e.member_count !== 1 ? "s" : ""} — Enrolled{" "}
                        {new Date(e.enrolled_at).toLocaleDateString()}
                      </span>
                    </div>
                  </div>
                  {isAdmin && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive"
                      onClick={() => unenrollMutation.mutate(e.group_id)}
                      disabled={unenrollMutation.isPending}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Enroll Groups Dialog (Admin only) ─────────────────────────

function EnrollGroupsDialog({
  courseId,
  enrolledGroupIds,
}: {
  courseId: string
  enrolledGroupIds: string[]
}) {
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const { data: groupsData, isLoading } = useQuery({
    queryKey: ["groups"],
    queryFn: () => apiFetch("/api/v1/groups/"),
    enabled: open,
  })

  const groups = (groupsData?.data || []).filter(
    (g: any) => !enrolledGroupIds.includes(g.id),
  )

  const enrollMutation = useMutation({
    mutationFn: () =>
      apiFetch(`/api/v1/courses/${courseId}/enrollments/`, {
        method: "POST",
        body: JSON.stringify({ group_ids: selected }),
      }),
    onSuccess: (data) => {
      showSuccessToast(`${data.length} group(s) enrolled`)
      setOpen(false)
      setSelected([])
      queryClient.invalidateQueries({ queryKey: ["enrollments", courseId] })
    },
    onError: (err: Error) => showErrorToast(err.message),
  })

  const toggle = (id: string) =>
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    )

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          <UsersRound className="mr-2 h-4 w-4" />
          Enroll Groups
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Enroll Groups</DialogTitle>
          <DialogDescription>
            Select student groups to enroll in this course.
          </DialogDescription>
        </DialogHeader>
        <div className="py-4 max-h-80 overflow-y-auto">
          {isLoading ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              Loading groups...
            </p>
          ) : groups.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              No unenrolled groups available. Create groups in the Groups page
              first.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              {groups.map((g: any) => (
                <label
                  key={g.id}
                  htmlFor={`group-${g.id}`}
                  className="flex items-center gap-3 p-2 rounded-md hover:bg-muted cursor-pointer"
                >
                  <Checkbox
                    id={`group-${g.id}`}
                    checked={selected.includes(g.id)}
                    onCheckedChange={() => toggle(g.id)}
                  />
                  <div className="flex flex-col">
                    <span className="text-sm font-medium">{g.name}</span>
                    <span className="text-xs text-muted-foreground">
                      {g.member_count} member
                      {g.member_count !== 1 ? "s" : ""}
                    </span>
                  </div>
                </label>
              ))}
            </div>
          )}
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">Cancel</Button>
          </DialogClose>
          <LoadingButton
            onClick={() => enrollMutation.mutate()}
            loading={enrollMutation.isPending}
            disabled={selected.length === 0}
          >
            Enroll {selected.length > 0 ? `(${selected.length})` : ""}
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

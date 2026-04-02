import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, redirect } from "@tanstack/react-router"
import { Plus, Trash2, UserMinus, UserPlus } from "lucide-react"
import { useState } from "react"
import { OpenAPI, UsersService } from "@/client"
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
import useCustomToast from "@/hooks/useCustomToast"

export const Route = createFileRoute("/_layout/groups")({
  component: GroupsPage,
  beforeLoad: async () => {
    const user = await UsersService.readUserMe()
    if (user.role !== "admin") {
      throw redirect({ to: "/" })
    }
  },
})

const api = (path: string, opts?: RequestInit) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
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

function GroupsPage() {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [createOpen, setCreateOpen] = useState(false)
  const [newName, setNewName] = useState("")
  const [selectedGroup, setSelectedGroup] = useState<string | null>(null)

  const { data: groupsData, isLoading } = useQuery({
    queryKey: ["groups"],
    queryFn: () => api("/api/v1/groups/"),
  })

  const { data: groupDetail } = useQuery({
    queryKey: ["group-detail", selectedGroup],
    queryFn: () => api(`/api/v1/groups/${selectedGroup}`),
    enabled: !!selectedGroup,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      api("/api/v1/groups/", {
        method: "POST",
        body: JSON.stringify({ name: newName }),
      }),
    onSuccess: () => {
      showSuccessToast("Group created")
      setCreateOpen(false)
      setNewName("")
      qc.invalidateQueries({ queryKey: ["groups"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const deleteMutation = useMutation({
    mutationFn: (groupId: string) =>
      api(`/api/v1/groups/${groupId}`, { method: "DELETE" }),
    onSuccess: () => {
      showSuccessToast("Group deleted")
      if (selectedGroup) setSelectedGroup(null)
      qc.invalidateQueries({ queryKey: ["groups"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const removeMemberMutation = useMutation({
    mutationFn: ({
      groupId,
      studentId,
    }: {
      groupId: string
      studentId: string
    }) =>
      api(`/api/v1/groups/${groupId}/members/${studentId}`, {
        method: "DELETE",
      }),
    onSuccess: () => {
      showSuccessToast("Student removed from group")
      qc.invalidateQueries({ queryKey: ["group-detail", selectedGroup] })
      qc.invalidateQueries({ queryKey: ["groups"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const groups = groupsData?.data ?? []

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Student Groups</h1>
          <p className="text-muted-foreground">
            Manage student groups. Students can belong to one group at a time.
          </p>
        </div>
        <Dialog open={createOpen} onOpenChange={setCreateOpen}>
          <DialogTrigger asChild>
            <Button>
              <Plus className="mr-2 h-4 w-4" />
              New Group
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Create Group</DialogTitle>
              <DialogDescription>
                Create a new student group. You can add members after creation.
              </DialogDescription>
            </DialogHeader>
            <div className="grid gap-4 py-4">
              <div className="grid gap-2">
                <Label>Group Name</Label>
                <Input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="e.g. Group A, Lab Section 1"
                />
              </div>
            </div>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="outline">Cancel</Button>
              </DialogClose>
              <LoadingButton
                onClick={() => createMutation.mutate()}
                loading={createMutation.isPending}
                disabled={!newName.trim()}
              >
                Create
              </LoadingButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      {isLoading ? (
        <div className="grid gap-4 md:grid-cols-3">
          {[1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-32 rounded-xl" />
          ))}
        </div>
      ) : groups.length === 0 ? (
        <div className="text-center py-12 text-muted-foreground">
          No groups yet. Create one to get started.
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[1fr_1fr]">
          {/* Group list */}
          <div className="flex flex-col gap-3">
            <h2 className="text-lg font-semibold">All Groups</h2>
            {groups.map((g: any) => (
              <Card
                key={g.id}
                className={`cursor-pointer transition-colors ${selectedGroup === g.id ? "border-primary" : "hover:border-primary/50"}`}
                onClick={() => setSelectedGroup(g.id)}
              >
                <CardHeader className="py-4">
                  <div className="flex items-center justify-between">
                    <CardTitle className="text-base">{g.name}</CardTitle>
                    <div className="flex items-center gap-2">
                      <Badge variant="secondary">
                        {g.member_count} member{g.member_count !== 1 ? "s" : ""}
                      </Badge>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-destructive"
                        onClick={(e) => {
                          e.stopPropagation()
                          deleteMutation.mutate(g.id)
                        }}
                        disabled={deleteMutation.isPending}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                </CardHeader>
              </Card>
            ))}
          </div>

          {/* Group detail */}
          {selectedGroup && groupDetail ? (
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between">
                  <div>
                    <CardTitle>{groupDetail.name}</CardTitle>
                    <CardDescription>
                      {groupDetail.members.length} member
                      {groupDetail.members.length !== 1 ? "s" : ""}
                    </CardDescription>
                  </div>
                  <AddMembersDialog
                    groupId={selectedGroup}
                    currentMemberIds={groupDetail.members.map((m: any) => m.id)}
                  />
                </div>
              </CardHeader>
              <CardContent>
                {groupDetail.members.length === 0 ? (
                  <p className="text-sm text-muted-foreground text-center py-6">
                    No members yet. Click "Add Members" to add students.
                  </p>
                ) : (
                  <div className="flex flex-col gap-2">
                    {groupDetail.members.map((m: any) => (
                      <div
                        key={m.id}
                        className="flex items-center justify-between p-2 rounded-md hover:bg-muted"
                      >
                        <div>
                          <p className="text-sm font-medium">
                            {m.full_name || m.email}
                          </p>
                          {m.full_name && (
                            <p className="text-xs text-muted-foreground">
                              {m.email}
                            </p>
                          )}
                        </div>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-destructive"
                          onClick={() =>
                            removeMemberMutation.mutate({
                              groupId: selectedGroup,
                              studentId: m.id,
                            })
                          }
                          disabled={removeMemberMutation.isPending}
                        >
                          <UserMinus className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className="py-12 text-center text-muted-foreground">
                Select a group to view and manage its members.
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}

// ── Add Members Dialog ────────────────────────────────────────

function AddMembersDialog({
  groupId,
  currentMemberIds,
}: {
  groupId: string
  currentMemberIds: string[]
}) {
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const { data: studentsData, isLoading } = useQuery({
    queryKey: ["all-students"],
    queryFn: () =>
      fetch(`${OpenAPI.BASE}/api/v1/users/students?limit=500`, {
        headers: {
          Authorization: `Bearer ${localStorage.getItem("access_token")}`,
        },
      }).then((r) => r.json()),
    enabled: open,
  })

  // Show all students, but mark those already in this group
  const students = (studentsData?.data ?? []).filter(
    (s: any) => !currentMemberIds.includes(s.id),
  )

  const addMutation = useMutation({
    mutationFn: () =>
      fetch(`${OpenAPI.BASE}/api/v1/groups/${groupId}/members`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${localStorage.getItem("access_token")}`,
        },
        body: JSON.stringify({ student_ids: selected }),
      }).then(async (r) => {
        if (!r.ok) {
          const b = await r.json().catch(() => ({}))
          throw new Error(b.detail || "Failed")
        }
        return r.json()
      }),
    onSuccess: () => {
      showSuccessToast("Members added")
      setOpen(false)
      setSelected([])
      qc.invalidateQueries({ queryKey: ["group-detail", groupId] })
      qc.invalidateQueries({ queryKey: ["groups"] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const toggle = (id: string) =>
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    )

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          <UserPlus className="mr-2 h-4 w-4" />
          Add Members
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add Students to Group</DialogTitle>
          <DialogDescription>
            Students already in another group will be moved to this group.
          </DialogDescription>
        </DialogHeader>
        <div className="py-4 max-h-80 overflow-y-auto">
          {isLoading ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              Loading students...
            </p>
          ) : students.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-4">
              No available students. All students are already in this group or
              no student accounts exist.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              {students.map((s: any) => (
                <label
                  key={s.id}
                  htmlFor={`student-${s.id}`}
                  className="flex items-center gap-3 p-2 rounded-md hover:bg-muted cursor-pointer"
                >
                  <Checkbox
                    id={`student-${s.id}`}
                    checked={selected.includes(s.id)}
                    onCheckedChange={() => toggle(s.id)}
                  />
                  <div className="flex flex-col">
                    <span className="text-sm font-medium">
                      {s.full_name || s.email}
                    </span>
                    {s.full_name && (
                      <span className="text-xs text-muted-foreground">
                        {s.email}
                      </span>
                    )}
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
            onClick={() => addMutation.mutate()}
            loading={addMutation.isPending}
            disabled={selected.length === 0}
          >
            Add {selected.length > 0 ? `(${selected.length})` : ""}
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

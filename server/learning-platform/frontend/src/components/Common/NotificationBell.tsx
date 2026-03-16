import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Bell, Check } from "lucide-react"
import { useState } from "react"
import { OpenAPI } from "@/client"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"

const api = (path: string, opts?: RequestInit) =>
  fetch(`${OpenAPI.BASE}${path}`, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${localStorage.getItem("access_token")}`,
      ...opts?.headers,
    },
  }).then(async (r) => {
    if (!r.ok) throw new Error("Failed")
    return r.json()
  })

export function NotificationBell() {
  const [open, setOpen] = useState(false)
  const qc = useQueryClient()

  const { data } = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api("/api/v1/notifications/?limit=20"),
    refetchInterval: 30000,
  })

  const markRead = useMutation({
    mutationFn: (id: string) =>
      api(`/api/v1/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  })

  const markAllRead = useMutation({
    mutationFn: () => api("/api/v1/notifications/read-all", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  })

  const unread = data?.unread_count ?? 0
  const notifications = data?.data ?? []

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" className="relative">
          <Bell className="h-4 w-4" />
          {unread > 0 && (
            <span className="absolute -top-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-destructive text-[10px] font-bold text-white">
              {unread > 9 ? "9+" : unread}
            </span>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-80">
        <DropdownMenuLabel className="flex items-center justify-between">
          <span>Notifications</span>
          {unread > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="h-auto py-0.5 px-2 text-xs"
              onClick={(e) => {
                e.preventDefault()
                markAllRead.mutate()
              }}
            >
              <Check className="mr-1 h-3 w-3" />
              Mark all read
            </Button>
          )}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <ScrollArea className="max-h-80">
          {notifications.length === 0 ? (
            <div className="py-6 text-center text-sm text-muted-foreground">
              No notifications
            </div>
          ) : (
            notifications.map((n: any) => (
              <DropdownMenuItem
                key={n.id}
                className="flex flex-col items-start gap-1 py-3 cursor-pointer"
                onClick={() => {
                  if (!n.is_read) markRead.mutate(n.id)
                  if (n.related_url) window.location.href = n.related_url
                }}
              >
                <div className="flex items-center gap-2 w-full">
                  {!n.is_read && (
                    <span className="h-2 w-2 shrink-0 rounded-full bg-blue-500" />
                  )}
                  <span className="font-medium text-sm truncate">
                    {n.title}
                  </span>
                </div>
                <span className="text-xs text-muted-foreground line-clamp-2 pl-4">
                  {n.message}
                </span>
                <span className="text-[10px] text-muted-foreground pl-4">
                  {new Date(n.created_at).toLocaleString()}
                </span>
              </DropdownMenuItem>
            ))
          )}
        </ScrollArea>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

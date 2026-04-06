import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  CheckCircle,
  ChevronDown,
  ChevronUp,
  Loader2,
  Play,
  Settings2,
  Shield,
  XCircle,
} from "lucide-react"
import { useState } from "react"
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import useCustomToast from "@/hooks/useCustomToast"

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

const MOSS_LANGUAGES = [
  { value: "c", label: "C" },
  { value: "cc", label: "C++" },
  { value: "java", label: "Java" },
  { value: "python", label: "Python" },
  { value: "javascript", label: "JavaScript" },
  { value: "csharp", label: "C#" },
  { value: "haskell", label: "Haskell" },
  { value: "ml", label: "ML" },
  { value: "pascal", label: "Pascal" },
  { value: "perl", label: "Perl" },
  { value: "matlab", label: "MATLAB" },
  { value: "vhdl", label: "VHDL" },
  { value: "verilog", label: "Verilog" },
  { value: "fortran", label: "Fortran" },
  { value: "mips", label: "MIPS" },
  { value: "prolog", label: "Prolog" },
  { value: "plsql", label: "PL/SQL" },
  { value: "scheme", label: "Scheme" },
  { value: "ada", label: "Ada" },
  { value: "lisp", label: "Lisp" },
  { value: "modula2", label: "Modula-2" },
  { value: "a8086", label: "8086 Assembly" },
  { value: "vb", label: "Visual Basic" },
  { value: "ascii", label: "Plain Text" },
]

// ── Main MOSS Section Component ─────────────────────────────

export function MossSection({
  assignmentId,
}: {
  assignmentId: string
}) {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [configOpen, setConfigOpen] = useState(false)
  const [showLogs, setShowLogs] = useState(false)

  const { data: mossConfig } = useQuery({
    queryKey: ["moss-config", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/moss/config`),
  })

  const { data: mossResults } = useQuery({
    queryKey: ["moss-results", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/moss/results`).catch(
        () => null,
      ),
    refetchInterval: (query) => {
      const data = query.state.data as any
      if (!data) return false
      if (data.status === "Running" || data.status === "Pending") return 5000
      return false
    },
  })

  const { data: snapshots } = useQuery({
    queryKey: ["moss-snapshots", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/moss/snapshots`).catch(
        () => [],
      ),
  })

  const { data: logsData } = useQuery({
    queryKey: ["moss-logs", assignmentId],
    queryFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/moss/logs`),
    enabled: showLogs && !!mossResults,
    refetchInterval: mossResults?.status === "Running" ? 5000 : false,
  })

  const runMutation = useMutation({
    mutationFn: () =>
      apiJson(`/api/v1/assignments/${assignmentId}/moss/run`, {
        method: "POST",
      }),
    onSuccess: () => {
      showSuccessToast("MOSS check started")
      qc.invalidateQueries({ queryKey: ["moss-results", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  const snapshotCount = Array.isArray(snapshots) ? snapshots.length : 0
  const hasMossId = mossConfig?.has_moss_user_id
  const isRunning =
    mossResults?.status === "Running" || mossResults?.status === "Pending"
  const isCompleted = mossResults?.status === "Completed"
  const report = mossResults?.report

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Shield className="h-5 w-5" />
            <CardTitle className="text-base">Plagiarism Check (MOSS)</CardTitle>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setConfigOpen(true)}
            >
              <Settings2 className="mr-2 h-3 w-3" />
              Configure
            </Button>
            <LoadingButton
              size="sm"
              onClick={() => runMutation.mutate()}
              loading={runMutation.isPending || isRunning}
              disabled={!hasMossId || snapshotCount < 2}
            >
              <Play className="mr-2 h-3 w-3" />
              {isRunning ? "Running..." : "Run Check"}
            </LoadingButton>
          </div>
        </div>
        <CardDescription>
          {!hasMossId ? (
            <span className="text-destructive">
              Set your MOSS user ID in User Settings before running checks.
            </span>
          ) : snapshotCount < 2 ? (
            <span>
              {snapshotCount} submission snapshot(s) stored. Need at least 2 to
              run a check.
            </span>
          ) : (
            <span>
              {snapshotCount} student submissions available for comparison.
            </span>
          )}
        </CardDescription>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        {isRunning && (
          <div className="flex items-center gap-3 p-3 rounded-md bg-blue-50 dark:bg-blue-950/30">
            <Loader2 className="h-4 w-4 animate-spin text-blue-500" />
            <div className="text-sm">
              <span className="font-medium">MOSS check in progress</span>
              <span className="text-muted-foreground ml-1">
                — sending files to Stanford, this may take a minute...
              </span>
            </div>
          </div>
        )}

        {isCompleted && report && (
          <>
            <div className="flex items-center gap-3 p-3 rounded-md bg-muted/50">
              {report.success ? (
                <CheckCircle className="h-4 w-4 text-green-500 shrink-0" />
              ) : (
                <XCircle className="h-4 w-4 text-destructive shrink-0" />
              )}
              <div className="text-sm">
                {report.success ? (
                  <>
                    <span className="font-medium">
                      {report.match_count} similarity match(es) found
                    </span>
                    <span className="text-muted-foreground ml-1">
                      across {report.students_checked} students (
                      {report.files_sent} files)
                    </span>
                  </>
                ) : (
                  <span className="text-destructive font-medium">
                    {report.error}
                  </span>
                )}
              </div>
            </div>

            {report.url && (
              <div className="text-sm">
                <span className="text-muted-foreground">Full report: </span>
                <a
                  href={report.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-primary underline"
                >
                  {report.url}
                </a>
              </div>
            )}

            {report.matches && report.matches.length > 0 && (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>File 1</TableHead>
                    <TableHead>Similarity</TableHead>
                    <TableHead>File 2</TableHead>
                    <TableHead>Similarity</TableHead>
                    <TableHead>Lines</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {report.matches.map((match: any, i: number) => {
                    const highSimilarity =
                      match.file1_percent >= 70 || match.file2_percent >= 70
                    return (
                      <TableRow
                        key={i}
                        className={
                          highSimilarity
                            ? "bg-red-50 dark:bg-red-950/20"
                            : ""
                        }
                      >
                        <TableCell className="font-mono text-xs">
                          {match.file1}
                        </TableCell>
                        <TableCell>
                          <SimilarityBadge percent={match.file1_percent} />
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {match.file2}
                        </TableCell>
                        <TableCell>
                          <SimilarityBadge percent={match.file2_percent} />
                        </TableCell>
                        <TableCell className="text-sm">
                          {match.lines_matched}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            )}
          </>
        )}

        {mossResults?.status === "Failed" && (
          <div className="flex items-center gap-2 p-3 rounded-md bg-destructive/10">
            <XCircle className="h-4 w-4 text-destructive shrink-0" />
            <span className="text-sm text-destructive font-medium">
              MOSS check failed.{" "}
              <button
                type="button"
                className="underline"
                onClick={() => setShowLogs(true)}
              >
                View logs
              </button>
            </span>
          </div>
        )}

        {mossResults && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setShowLogs(!showLogs)}
            className="self-start text-xs"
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
        )}

        {showLogs && logsData?.logs && (
          <pre className="p-3 rounded-md bg-muted/50 border text-xs font-mono overflow-x-auto max-h-64 overflow-y-auto whitespace-pre-wrap break-all leading-relaxed">
            {logsData.logs}
          </pre>
        )}
      </CardContent>

      <MossConfigDialog
        assignmentId={assignmentId}
        open={configOpen}
        onOpenChange={setConfigOpen}
        initialConfig={mossConfig?.moss_config}
      />
    </Card>
  )
}

function SimilarityBadge({ percent }: { percent: number }) {
  let variant: "default" | "secondary" | "destructive" | "outline" =
    "secondary"
  if (percent >= 70) variant = "destructive"
  else if (percent >= 40) variant = "default"

  return (
    <Badge variant={variant} className="font-mono text-xs">
      {percent}%
    </Badge>
  )
}

function MossConfigDialog({
  assignmentId,
  open,
  onOpenChange,
  initialConfig,
}: {
  assignmentId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  initialConfig?: any
}) {
  const qc = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const cfg = initialConfig || {}
  const [language, setLanguage] = useState(cfg.language || "c")
  const [ignoreLimit, setIgnoreLimit] = useState(cfg.ignore_limit ?? 10)
  const [numMatching, setNumMatching] = useState(cfg.num_matching ?? 250)
  const [directoryMode, setDirectoryMode] = useState(
    cfg.directory_mode ?? true,
  )
  const [comment, setComment] = useState(cfg.comment || "")
  const [experimental, setExperimental] = useState(cfg.experimental ?? false)
  const [basePatterns, setBasePatterns] = useState(
    (cfg.base_file_patterns || []).join(", "),
  )

  const saveMutation = useMutation({
    mutationFn: () =>
      fetch(
        `${OpenAPI.BASE}/api/v1/assignments/${assignmentId}/moss/config`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${localStorage.getItem("access_token")}`,
          },
          body: JSON.stringify({
            language,
            ignore_limit: ignoreLimit,
            num_matching: numMatching,
            directory_mode: directoryMode,
            comment,
            experimental,
            base_file_patterns: basePatterns
              .split(",")
              .map((s: string) => s.trim())
              .filter(Boolean),
          }),
        },
      ).then(async (r) => {
        if (!r.ok) {
          const b = await r.json().catch(() => ({}))
          throw new Error(b.detail || "Save failed")
        }
        return r.json()
      }),
    onSuccess: () => {
      showSuccessToast("MOSS config saved")
      onOpenChange(false)
      qc.invalidateQueries({ queryKey: ["moss-config", assignmentId] })
    },
    onError: (e: Error) => showErrorToast(e.message),
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>MOSS Configuration</DialogTitle>
          <DialogDescription>
            Configure plagiarism detection settings. These map directly to MOSS
            server parameters.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 py-4">
          <div className="grid gap-2">
            <Label>Language</Label>
            <Select value={language} onValueChange={setLanguage}>
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {MOSS_LANGUAGES.map((l) => (
                  <SelectItem key={l.value} value={l.value}>
                    {l.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="grid gap-2">
            <Label>
              Ignore Limit{" "}
              <span className="text-muted-foreground font-normal">
                (MOSS -m)
              </span>
            </Label>
            <Input
              type="number"
              min={2}
              max={1000}
              value={ignoreLimit}
              onChange={(e) => setIgnoreLimit(Number(e.target.value))}
            />
            <p className="text-xs text-muted-foreground">
              Max times a code passage may appear before being ignored. Increase
              for assignments with common boilerplate.
            </p>
          </div>

          <div className="grid gap-2">
            <Label>
              Max Matching Pairs{" "}
              <span className="text-muted-foreground font-normal">
                (MOSS -n)
              </span>
            </Label>
            <Input
              type="number"
              min={1}
              max={1000}
              value={numMatching}
              onChange={(e) => setNumMatching(Number(e.target.value))}
            />
          </div>

          <div className="grid gap-2">
            <Label>
              Base File Patterns{" "}
              <span className="text-muted-foreground font-normal">
                (starter code to ignore)
              </span>
            </Label>
            <Input
              placeholder="e.g. main_base.c, utils.h"
              value={basePatterns}
              onChange={(e) => setBasePatterns(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Comma-separated file names from the evaluation bundle to use as
              base files. MOSS ignores code matching these files.
            </p>
          </div>

          <div className="grid gap-2">
            <Label>Comment</Label>
            <Input
              placeholder="Optional comment for the MOSS submission"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
          </div>

          <div className="flex items-center gap-3">
            <Checkbox
              id="dir-mode"
              checked={directoryMode}
              onCheckedChange={(v) => setDirectoryMode(!!v)}
            />
            <Label htmlFor="dir-mode" className="font-normal">
              Directory mode{" "}
              <span className="text-muted-foreground">
                (MOSS -d, treat each student's folder as one submission)
              </span>
            </Label>
          </div>

          <div className="flex items-center gap-3">
            <Checkbox
              id="experimental"
              checked={experimental}
              onCheckedChange={(v) => setExperimental(!!v)}
            />
            <Label htmlFor="experimental" className="font-normal">
              Experimental server{" "}
              <span className="text-muted-foreground">(MOSS -x)</span>
            </Label>
          </div>
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">Cancel</Button>
          </DialogClose>
          <LoadingButton
            onClick={() => saveMutation.mutate()}
            loading={saveMutation.isPending}
          >
            Save Config
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

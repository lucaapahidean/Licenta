import { createFileRoute } from "@tanstack/react-router"
import { ShieldCheck } from "lucide-react"

// The page SEB is configured to treat as its Quit URL. SEB quits (unlocks the
// device) as soon as it loads this URL, so the app redirects here when the exam
// ends — either because the student finished or the professor closed the
// assignment. Outside SEB it's just a confirmation that the exam is over.
export const Route = createFileRoute("/seb-quit")({
  component: SebQuit,
})

function SebQuit() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 p-8 text-center">
      <ShieldCheck className="h-12 w-12 text-green-600" />
      <h1 className="text-2xl font-bold tracking-tight">Exam ended</h1>
      <p className="max-w-md text-muted-foreground">
        Your exam session is over and Safe Exam Browser can be closed. Open the
        platform again in a normal browser to review your submissions and
        results.
      </p>
    </div>
  )
}

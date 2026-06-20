import {
  createContext,
  type ReactNode,
  useContext,
  useMemo,
  useState,
} from "react"

// Exam-lock context: when a student is taking a Safe Exam Browser assignment,
// the assignment page flips this on so the surrounding layout (sidebar nav,
// notification bell, account menu) hides every link that would let them leave
// the exam and reach other assignments/resources. SEB itself enforces the
// kiosk; this just removes the in-app escape hatches (SEB objective #5).

interface ExamLockValue {
  locked: boolean
  setLocked: (locked: boolean) => void
}

const ExamLockContext = createContext<ExamLockValue>({
  locked: false,
  setLocked: () => {},
})

export function ExamLockProvider({ children }: { children: ReactNode }) {
  const [locked, setLocked] = useState(false)
  const value = useMemo(() => ({ locked, setLocked }), [locked])
  return (
    <ExamLockContext.Provider value={value}>
      {children}
    </ExamLockContext.Provider>
  )
}

export function useExamLock() {
  return useContext(ExamLockContext)
}

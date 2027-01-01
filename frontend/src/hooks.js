import { useCallback, useEffect, useState } from "react"
import { get } from "./api"

export function useDocuments(active = true) {
  const [docs, setDocs] = useState([])
  const [error, setError] = useState("")
  const reload = useCallback(async () => {
    try {
      const data = await get("/documents")
      setDocs(Array.isArray(data.documents) ? data.documents : [])
      setError("")
    } catch (err) {
      setError(err.message)
    }
  }, [])
  useEffect(() => { if (active) reload() }, [active, reload])
  return { docs, reload, error }
}

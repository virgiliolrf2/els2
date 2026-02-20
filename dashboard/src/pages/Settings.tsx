import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { useUIStore } from '@/store/ui'

export default function Settings() {
  const navigate = useNavigate()
  const openSettings = useUIStore((s) => s.openSettings)

  useEffect(() => {
    openSettings()
    navigate('/', { replace: true })
  }, [openSettings, navigate])

  return null
}

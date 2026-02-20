import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { useAuthStore } from '@/store/auth'
import ElysiumLogo from '@/components/ui/ElysiumLogo'
import { useLogin } from '@/api/account'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'

export default function Login() {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const navigate = useNavigate()
  const setAuth = useAuthStore((s) => s.setAuth)
  const login = useLogin()

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')

    login.mutate(
      { email, password },
      {
        onSuccess: (data) => {
          setAuth(data.api_key, {
            email: data.email,
            wallet_id: data.wallet_id,
            balance: data.balance,
            plan: data.plan,
          })
          navigate('/')
        },
        onError: (err) => {
          setError(err.message || 'Invalid credentials')
        },
      },
    )
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50 px-4">
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4 }}
        className="w-full max-w-sm"
      >
        {/* Logo */}
        <div className="flex flex-col items-center mb-8">
          <div className="mb-4 shadow-glow rounded-full">
            <ElysiumLogo size={56} />
          </div>
          <h1 className="text-2xl font-semibold text-gray-900 tracking-tight">
            Welcome back
          </h1>
          <p className="text-sm text-gray-500 mt-1">Sign in to Elysium</p>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="bg-white rounded-2xl shadow-card border border-gray-100 p-6 space-y-4">
          <Input
            label="Email"
            type="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <Input
            label="Password"
            type="password"
            placeholder="Enter your password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          {error && (
            <p className="text-sm text-red-500 text-center">{error}</p>
          )}
          <Button
            type="submit"
            size="lg"
            loading={login.isPending}
            className="w-full"
          >
            Sign in
          </Button>
        </form>

        <p className="text-center text-xs text-gray-400 mt-6">
          One click to train AI
        </p>
      </motion.div>
    </div>
  )
}

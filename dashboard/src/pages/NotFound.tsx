import { Link } from 'react-router-dom'
import { motion } from 'framer-motion'
import { MapPinOff } from 'lucide-react'

export default function NotFound() {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={{ duration: 0.25 }}
      className="flex flex-col items-center justify-center py-32 text-center"
    >
      <div className="w-16 h-16 rounded-2xl bg-gray-100 flex items-center justify-center mb-6">
        <MapPinOff className="w-8 h-8 text-gray-400" />
      </div>
      <h1 className="text-4xl font-display font-bold text-gray-900 mb-2">404</h1>
      <p className="text-gray-500 mb-8">Page not found</p>
      <Link
        to="/"
        className="px-5 py-2.5 bg-brand-600 text-white rounded-xl text-sm font-medium hover:bg-brand-700 transition-colors"
      >
        Go to Dashboard
      </Link>
    </motion.div>
  )
}

import { useState, useCallback } from 'react'
import { motion, AnimatePresence, Reorder } from 'framer-motion'
import { Package } from 'lucide-react'
import Badge from '@/components/ui/Badge'
import KanbanModelCard from '@/components/models/KanbanModelCard'

export interface KanbanItem {
  id: string
  name: string
  version?: number
  loss?: number | null
  method?: string | null
  timeAgo: string
  stage: 'draft' | 'staging' | 'production'
  registryId?: number
  jobId?: string
  tags?: string[]
}

interface KanbanColumn {
  stage: string
  label: string
  dot: string
  bg: string
}

interface DraggableKanbanProps {
  items: KanbanItem[]
  columns: KanbanColumn[]
  onPromote: (itemId: string) => void
  onArchive: (itemId: string) => void
  onDetails: (itemId: string) => void
  onDrop: (itemId: string, newStage: string) => void
  onDelete?: (itemId: string) => void
}

const stageBadgeVariant: Record<string, 'default' | 'success' | 'warning' | 'error' | 'info' | 'purple'> = {
  draft: 'default',
  staging: 'warning',
  production: 'success',
}

/** A single Kanban column with drag support. */
function KanbanColumnView({
  column,
  items,
  onPromote,
  onArchive,
  onDetails,
  onDelete,
  dragOverStage,
  onDragStart,
  onDragEnd,
  onDragOver,
  onDropEvent,
}: {
  column: KanbanColumn
  items: KanbanItem[]
  onPromote: (id: string) => void
  onArchive: (id: string) => void
  onDetails: (id: string) => void
  onDelete?: (id: string) => void
  dragOverStage: string | null
  onDragStart: (itemId: string) => void
  onDragEnd: () => void
  onDragOver: (e: React.DragEvent, stage: string) => void
  onDropEvent: (e: React.DragEvent, stage: string) => void
}) {
  const isDragOver = dragOverStage === column.stage

  return (
    <div
      className={`
        flex flex-col min-w-[280px] flex-1
        rounded-2xl border transition-all duration-200
        ${isDragOver
          ? 'border-brand-300 bg-brand-50/30 shadow-brand-sm'
          : 'border-white/10 bg-white/[0.03]'
        }
      `}
      onDragOver={(e) => onDragOver(e, column.stage)}
      onDrop={(e) => onDropEvent(e, column.stage)}
    >
      {/* Column header */}
      <div className="px-4 py-3 border-b border-white/[0.06]">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className={`w-2 h-2 rounded-full ${column.dot}`} />
            <h3 className="text-sm font-semibold text-gray-300">{column.label}</h3>
          </div>
          <Badge variant={stageBadgeVariant[column.stage] ?? 'default'}>
            {items.length}
          </Badge>
        </div>
      </div>

      {/* Cards */}
      <div className="flex-1 p-3 space-y-3 min-h-[200px] overflow-y-auto max-h-[calc(100vh-320px)]">
        <AnimatePresence mode="popLayout">
          {items.map((item) => (
            <motion.div
              key={item.id}
              layout
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.95 }}
              transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              draggable
              onDragStart={() => onDragStart(item.id)}
              onDragEnd={onDragEnd}
              className="cursor-grab active:cursor-grabbing"
            >
              <KanbanModelCard
                name={item.name}
                version={item.version}
                loss={item.loss}
                method={item.method}
                timeAgo={item.timeAgo}
                stage={item.stage}
                onPromote={
                  item.stage !== 'production'
                    ? () => onPromote(item.id)
                    : undefined
                }
                onDetails={() => onDetails(item.id)}
                onArchive={() => onArchive(item.id)}
                onDelete={
                  onDelete && item.stage === 'draft'
                    ? () => onDelete(item.id)
                    : undefined
                }
              />
            </motion.div>
          ))}
        </AnimatePresence>

        {/* Empty column state */}
        {items.length === 0 && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className={`
              flex flex-col items-center justify-center py-10 rounded-xl border-2 border-dashed
              transition-colors duration-200
              ${isDragOver
                ? 'border-brand-300 bg-brand-50/30'
                : 'border-white/10 bg-white/5'
              }
            `}
          >
            <Package className={`w-6 h-6 mb-2 ${isDragOver ? 'text-brand-400' : 'text-gray-300'}`} />
            <p className={`text-xs ${isDragOver ? 'text-brand-500' : 'text-gray-400'}`}>
              {isDragOver ? 'Drop here' : 'No models'}
            </p>
          </motion.div>
        )}
      </div>
    </div>
  )
}

export default function DraggableKanban({
  items,
  columns,
  onPromote,
  onArchive,
  onDetails,
  onDrop,
  onDelete,
}: DraggableKanbanProps) {
  const [draggedItemId, setDraggedItemId] = useState<string | null>(null)
  const [dragOverStage, setDragOverStage] = useState<string | null>(null)

  const handleDragStart = useCallback((itemId: string) => {
    setDraggedItemId(itemId)
  }, [])

  const handleDragEnd = useCallback(() => {
    setDraggedItemId(null)
    setDragOverStage(null)
  }, [])

  const handleDragOver = useCallback((e: React.DragEvent, stage: string) => {
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    setDragOverStage(stage)
  }, [])

  const handleDrop = useCallback(
    (e: React.DragEvent, newStage: string) => {
      e.preventDefault()
      setDragOverStage(null)

      if (!draggedItemId) return

      // Find the dragged item to check if stage actually changed
      const item = items.find((i) => i.id === draggedItemId)
      if (item && item.stage !== newStage) {
        onDrop(draggedItemId, newStage)
      }

      setDraggedItemId(null)
    },
    [draggedItemId, items, onDrop],
  )

  // Group items by stage/column
  const itemsByStage = columns.reduce<Record<string, KanbanItem[]>>(
    (acc, col) => {
      acc[col.stage] = items.filter((item) => item.stage === col.stage)
      return acc
    },
    {},
  )

  return (
    <div className="flex gap-4 overflow-x-auto pb-4">
      {columns.map((column) => (
        <KanbanColumnView
          key={column.stage}
          column={column}
          items={itemsByStage[column.stage] ?? []}
          onPromote={onPromote}
          onArchive={onArchive}
          onDetails={onDetails}
          onDelete={onDelete}
          dragOverStage={dragOverStage}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDragOver={handleDragOver}
          onDropEvent={handleDrop}
        />
      ))}
    </div>
  )
}

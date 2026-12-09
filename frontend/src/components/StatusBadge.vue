<script setup>
/**
 * Pastille de statut réutilisable.
 * Les libellés sont fournis par l'API (`status_label`) ; on retombe sur un
 * dictionnaire local quand le document est encore en cours d'upload local.
 */
import { computed } from 'vue'

const props = defineProps({
  status: { type: String, required: true },
  label: { type: String, default: '' }
})

const FALLBACK = {
  PENDING: 'En attente',
  PROCESSING: 'Traitement en cours',
  SUBMITTED: 'À vérifier',
  VERIFIED: 'Validé',
  REJECTED: 'Rejeté'
}

const text = computed(() => props.label || FALLBACK[props.status] || props.status)
</script>

<template>
  <span class="status-pill" :class="`status-${status}`">{{ text }}</span>
</template>

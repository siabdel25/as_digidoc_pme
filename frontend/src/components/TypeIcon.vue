<script setup>
/** Icône + libellé du type de document (invoice / quote / deliverynote — nom du modèle concret). */
import { computed } from 'vue'

const props = defineProps({
  type: { type: String, required: true }
})

const config = computed(
  () =>
    ({
      invoice: { icon: 'bi-receipt', label: 'Facture', color: 'text-primary' },
      quote: { icon: 'bi-file-earmark-text', label: 'Devis', color: 'text-info' },
      deliverynote: { icon: 'bi-truck', label: 'Bon de livraison', color: 'text-success' }
    })[props.type] || { icon: 'bi-file-earmark', label: 'Document', color: 'text-secondary' }
)
</script>

<template>
  <span class="d-inline-flex align-items-center gap-2">
    <i class="bi fs-5" :class="[config.icon, config.color]"></i>
    <span class="visually-hidden-on-mobile">{{ config.label }}</span>
  </span>
</template>

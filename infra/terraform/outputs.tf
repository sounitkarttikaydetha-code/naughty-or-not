output "container_app_fqdn" {
  description = "Internal FQDN of the Clearance Check API Container App."
  value       = azurerm_container_app.api.ingress[0].fqdn
}

output "postgres_fqdn" {
  description = "Private FQDN of the PostgreSQL Flexible Server."
  value       = azurerm_postgresql_flexible_server.pg.fqdn
}

output "key_vault_uri" {
  description = "URI of the private Key Vault."
  value       = azurerm_key_vault.kv.vault_uri
}

output "log_analytics_workspace_id" {
  description = "Log Analytics Workspace ID."
  value       = azurerm_log_analytics_workspace.law.id
}

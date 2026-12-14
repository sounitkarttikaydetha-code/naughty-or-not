variable "location" {
  description = "Azure region for all resources (default Central India so data stays in India)."
  type        = string
  default     = "centralindia"
}

variable "environment" {
  description = "Deployment environment label (e.g. nonprod, uat, prod)."
  type        = string
  default     = "nonprod"
}

variable "name_prefix" {
  description = "Naming prefix for Azure resources."
  type        = string
  default     = "clearancecheck"
}

variable "resource_group_name" {
  description = "Target Resource Group name supplied by Group IT."
  type        = string
}

variable "vnet_address_space" {
  description = "CIDR block for the private VNet."
  type        = list(string)
  default     = ["10.40.0.0/16"]
}

variable "aca_subnet_cidr" {
  description = "Subnet CIDR delegated to Azure Container Apps Environment."
  type        = string
  default     = "10.40.0.0/23"
}

variable "postgres_subnet_cidr" {
  description = "Subnet CIDR delegated to PostgreSQL Flexible Server."
  type        = string
  default     = "10.40.2.0/24"
}

variable "private_endpoints_subnet_cidr" {
  description = "Subnet CIDR for Key Vault and Container Registry Private Endpoints."
  type        = string
  default     = "10.40.3.0/24"
}

variable "container_image" {
  description = "Container image URI in Group Container Registry."
  type        = string
}

variable "api_workers" {
  description = "Number of Uvicorn worker processes per Container App replica."
  type        = number
  default     = 4
}

variable "api_cpu" {
  description = "CPU cores per API container replica."
  type        = number
  default     = 2.0
}

variable "api_memory" {
  description = "Memory per API container replica."
  type        = string
  default     = "4Gi"
}

variable "min_replicas" {
  description = "Minimum Container App replicas."
  type        = number
  default     = 1
}

variable "max_replicas" {
  description = "Maximum Container App replicas."
  type        = number
  default     = 4
}

variable "postgres_sku_name" {
  description = "SKU for Azure Database for PostgreSQL Flexible Server."
  type        = string
  default     = "GP_Standard_D2s_v3"
}

variable "postgres_storage_mb" {
  description = "Allocated storage in MB for PostgreSQL Flexible Server."
  type        = number
  default     = 65536
}

variable "postgres_admin_login" {
  description = "PostgreSQL administrator username placeholder."
  type        = string
  default     = "pgadmin_placeholder"
}

variable "postgres_admin_password" {
  description = "PostgreSQL administrator password (supplied via secret manager / Key Vault at deploy time)."
  type        = string
  sensitive   = true
}

variable "entra_tenant_id" {
  description = "Microsoft Entra ID Tenant ID placeholder."
  type        = string
}

variable "entra_client_id" {
  description = "Microsoft Entra ID App Registration Client ID placeholder."
  type        = string
}

variable "tags" {
  description = "Standard governance tags required by Group IT."
  type        = map(string)
  default     = {}
}

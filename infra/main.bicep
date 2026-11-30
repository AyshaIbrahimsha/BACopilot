// BA Copilot - Azure landing zone for one environment (dev | staging | prod).
// Deploy: az deployment group create -g rg-bacopilot-<env> -f infra/main.bicep -p infra/<env>.parameters.json
targetScope = 'resourceGroup'

@allowed(['dev', 'staging', 'prod'])
param env string
param location string = resourceGroup().location
param namePrefix string = 'bacopilot'
@description('Entra tenant hosting the app registrations')
param entraTenantId string
@description('App ID URI of the API app registration, e.g. api://<client-id>')
param entraApiAudience string
@description('Existing Azure OpenAI account name (same resource group) used as fallback LLM')
param azureOpenAiAccountName string
param azureOpenAiDeployment string = 'gpt-4o'
param apiImage string
param webImage string
@secure()
param postgresAdminPassword string
param webOrigin string

var suffix = '${namePrefix}-${env}'
var uniq = uniqueString(resourceGroup().id)
var isProd = env == 'prod'
var tags = { app: 'ba-copilot', env: env, dataClassification: 'confidential' }

// ------------------------------------------------------------------ identity & observability
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${suffix}'
  location: location
  tags: tags
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${suffix}'
  location: location
  tags: tags
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: isProd ? 365 : 30 }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${suffix}'
  location: location
  kind: 'web'
  tags: tags
  properties: { Application_Type: 'web', WorkspaceResourceId: logs.id }
}

// ------------------------------------------------------------------ network
resource vnet 'Microsoft.Network/virtualNetworks@2024-01-01' = {
  name: 'vnet-${suffix}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.40.0.0/16'] }
    subnets: [
      {
        name: 'snet-apps'
        properties: {
          addressPrefix: '10.40.0.0/23'
          delegations: [{ name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'snet-db'
        properties: {
          addressPrefix: '10.40.2.0/24'
          delegations: [{ name: 'pg', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }]
        }
      }
      { name: 'snet-pe', properties: { addressPrefix: '10.40.3.0/24' } }
    ]
  }
}

resource pgDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: '${suffix}.private.postgres.database.azure.com'
  location: 'global'
  tags: tags
}

resource pgDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: pgDns
  name: 'link-${suffix}'
  location: 'global'
  properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
}

// ------------------------------------------------------------------ data
resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2023-12-01-preview' = {
  name: 'psql-${suffix}-${uniq}'
  location: location
  tags: tags
  sku: isProd ? { name: 'Standard_D4ds_v5', tier: 'GeneralPurpose' } : { name: 'Standard_B2ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: 'bacadmin'
    administratorLoginPassword: postgresAdminPassword
    storage: { storageSizeGB: isProd ? 256 : 32, autoGrow: 'Enabled' }
    backup: { backupRetentionDays: isProd ? 35 : 7, geoRedundantBackup: isProd ? 'Enabled' : 'Disabled' }
    highAvailability: { mode: isProd ? 'ZoneRedundant' : 'Disabled' }
    network: { delegatedSubnetResourceId: vnet.properties.subnets[1].id, privateDnsZoneArmResourceId: pgDns.id }
    authConfig: { activeDirectoryAuth: 'Enabled', passwordAuth: 'Enabled', tenantId: entraTenantId }
  }
  dependsOn: [pgDnsLink]
}

resource db 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2023-12-01-preview' = {
  parent: postgres
  name: 'bacopilot'
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('st${namePrefix}${env}${uniq}', 24)
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: isProd ? 'Standard_ZRS' : 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false // Entra / managed identity only
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: 'Disabled'
    encryption: { services: { blob: { enabled: true } }, keySource: 'Microsoft.Storage' }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: { enabled: true, days: 30 }
    isVersioningEnabled: true
  }
}

resource docsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'documents'
  properties: { publicAccess: 'None' }
}

resource blobPe 'Microsoft.Network/privateEndpoints@2024-01-01' = {
  name: 'pe-blob-${suffix}'
  location: location
  tags: tags
  properties: {
    subnet: { id: vnet.properties.subnets[2].id }
    privateLinkServiceConnections: [
      { name: 'blob', properties: { privateLinkServiceId: storage.id, groupIds: ['blob'] } }
    ]
  }
}

// Phase 5 (RAG): Azure AI Search - provisioned now so index/role wiring is stable.
resource search 'Microsoft.Search/searchServices@2024-06-01-preview' = {
  name: 'srch-${suffix}-${uniq}'
  location: location
  tags: tags
  sku: { name: isProd ? 'standard' : 'basic' }
  properties: {
    replicaCount: isProd ? 2 : 1
    partitionCount: 1
    publicNetworkAccess: 'disabled'
    disableLocalAuth: true
    semanticSearch: 'standard'
  }
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: take('kv-${namePrefix}-${env}-${uniq}', 24)
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    enablePurgeProtection: true
    softDeleteRetentionInDays: 90
    publicNetworkAccess: 'Enabled' // restrict to private endpoint in prod via policy
  }
}

// Secrets populated out-of-band by the platform team (never in source control):
//   anthropic-api-key, database-url
resource secretAnthropic 'Microsoft.KeyVault/vaults/secrets@2023-07-01' existing = {
  parent: kv
  name: 'anthropic-api-key'
}
resource secretDb 'Microsoft.KeyVault/vaults/secrets@2023-07-01' existing = {
  parent: kv
  name: 'database-url'
}

resource openai 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: azureOpenAiAccountName
}

// ------------------------------------------------------------------ RBAC for the workload identity
var roles = {
  blobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchIndexContributor: '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
}

resource raBlob 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, roles.blobDataContributor)
  scope: storage
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobDataContributor) }
}
resource raKv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, identity.id, roles.kvSecretsUser)
  scope: kv
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser) }
}
resource raOpenAi 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(openai.id, identity.id, roles.openAiUser)
  scope: openai
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser) }
}
resource raSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(search.id, identity.id, roles.searchIndexContributor)
  scope: search
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchIndexContributor) }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: take('acr${namePrefix}${env}${uniq}', 50)
  location: location
  tags: tags
  sku: { name: 'Premium' }
  properties: { adminUserEnabled: false }
}
resource raAcr 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identity.id, roles.acrPull)
  scope: acr
  properties: { principalId: identity.properties.principalId, principalType: 'ServicePrincipal', roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull) }
}

// ------------------------------------------------------------------ compute (Azure Container Apps)
resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${suffix}'
  location: location
  tags: tags
  properties: {
    vnetConfiguration: { infrastructureSubnetId: vnet.properties.subnets[0].id, internal: false }
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: { customerId: logs.properties.customerId, sharedKey: logs.listKeys().primarySharedKey }
    }
    zoneRedundant: isProd
  }
}

var apiEnv = [
  { name: 'BAC_ENV', value: env }
  { name: 'BAC_AUTH_DISABLED', value: 'false' }
  { name: 'BAC_ENTRA_TENANT_ID', value: entraTenantId }
  { name: 'BAC_ENTRA_API_AUDIENCE', value: entraApiAudience }
  { name: 'BAC_CORS_ORIGINS', value: '["${webOrigin}"]' }
  { name: 'BAC_STORAGE_BACKEND', value: 'azure' }
  // Hosted environments use paid, no-training providers; the free-tier Gemini default is for local dev only.
  { name: 'BAC_LLM_PRIMARY', value: 'claude' }
  { name: 'BAC_LLM_FALLBACK', value: 'azure_openai' }
  { name: 'BAC_AZURE_STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
  { name: 'BAC_AZURE_OPENAI_ENDPOINT', value: openai.properties.endpoint }
  { name: 'BAC_AZURE_OPENAI_DEPLOYMENT', value: azureOpenAiDeployment }
  { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
  { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }
  { name: 'BAC_DATABASE_URL', secretRef: 'database-url' }
]

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-${suffix}-api'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      activeRevisionsMode: 'Multiple' // blue/green via revision traffic split
      ingress: { external: true, targetPort: 8000, transport: 'http', allowInsecure: false }
      registries: [{ server: acr.properties.loginServer, identity: identity.id }]
      secrets: [
        { name: 'anthropic-api-key', keyVaultUrl: secretAnthropic.properties.secretUri, identity: identity.id }
        { name: 'database-url', keyVaultUrl: secretDb.properties.secretUri, identity: identity.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: { cpu: json('1.0'), memory: '2Gi' }
          env: apiEnv
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15 }
            { type: 'Readiness', httpGet: { path: '/ready', port: 8000 }, periodSeconds: 10 }
          ]
        }
      ]
      scale: {
        minReplicas: isProd ? 2 : 1
        maxReplicas: isProd ? 10 : 3
        rules: [{ name: 'http', http: { metadata: { concurrentRequests: '50' } } }]
      }
    }
  }
  dependsOn: [raAcr, raKv]
}

// Alembic migrations run as a manually-triggered job inside the VNet (Postgres has no public endpoint).
resource migrateJob 'Microsoft.App/jobs@2024-03-01' = {
  name: 'caj-${suffix}-migrate'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    environmentId: cae.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 900
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [{ server: acr.properties.loginServer, identity: identity.id }]
      secrets: [
        { name: 'database-url', keyVaultUrl: secretDb.properties.secretUri, identity: identity.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: apiImage
          command: ['alembic', 'upgrade', 'head']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'BAC_DATABASE_URL', secretRef: 'database-url' }
            { name: 'BAC_ENV', value: 'test' } // migration-only process: skip runtime auth/storage guards
          ]
        }
      ]
    }
  }
  dependsOn: [raAcr, raKv]
}

resource web 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-${suffix}-web'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      ingress: { external: true, targetPort: 3000, transport: 'http', allowInsecure: false }
      registries: [{ server: acr.properties.loginServer, identity: identity.id }]
    }
    template: {
      containers: [{ name: 'web', image: webImage, resources: { cpu: json('0.5'), memory: '1Gi' } }]
      scale: { minReplicas: isProd ? 2 : 1, maxReplicas: isProd ? 6 : 2 }
    }
  }
  dependsOn: [raAcr]
}

output apiUrl string = 'https://${api.properties.configuration.ingress.fqdn}'
output webUrl string = 'https://${web.properties.configuration.ingress.fqdn}'
output acrLoginServer string = acr.properties.loginServer
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output searchEndpoint string = 'https://${search.name}.search.windows.net'

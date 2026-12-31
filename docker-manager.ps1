param(
    [ValidateSet('Interactive', 'Scan', 'Current', 'Check', 'Backup', 'Up', 'Detached', 'Stop', 'Update')]
    [string]$Mode = 'Interactive',
    [string]$AppDirectory = $PSScriptRoot,
    [string]$ContainersDirectory = $PSScriptRoot,
    [string[]]$ExcludedDirectories = @(),
    [string]$ProjectDirectory,
    [ValidateSet('Count', 'Days')]
    [string]$BackupRetentionMode = 'Days',
    [ValidateRange(1, 36500)]
    [int]$BackupRetentionValue = 30
)

$script:AppDirectory = [System.IO.Path]::GetFullPath($AppDirectory)
$script:ContainersDirectory = [System.IO.Path]::GetFullPath($ContainersDirectory)
$script:ExcludedDirectories = @(
    $ExcludedDirectories |
        Where-Object { $_ } |
        ForEach-Object { [System.IO.Path]::GetFullPath($_).TrimEnd('\', '/') }
)

function Get-VersionFromLabels {
    param([object]$Labels)

    if ($null -eq $Labels) {
        return $null
    }

    $versionProperty = $Labels.PSObject.Properties['org.opencontainers.image.version']
    if ($null -ne $versionProperty -and $versionProperty.Value) {
        return ([string]$versionProperty.Value).Trim()
    }
    if ($Labels.build_version) {
        if ($Labels.build_version -match 'version:-\s*(v[0-9][\w.+-]*)') {
            return $matches[1]
        }
        return ([string]$Labels.build_version).Trim()
    }
    return $null
}

function Invoke-RegistryJson {
    param(
        [string]$Uri,
        [hashtable]$Headers
    )

    try {
        return Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 20 -ErrorAction Stop
    }
    catch {
        $response = $_.Exception.Response
        if ($null -eq $response -or [int]$response.StatusCode -ne 401) {
            throw
        }

        $challengeValues = $response.Headers.GetValues('WWW-Authenticate')
        if ($challengeValues.Count -eq 0 -or $challengeValues[0] -notmatch '^Bearer\s+') {
            throw
        }

        $challenge = $challengeValues[0]
        $parameters = @{}
        foreach ($match in [regex]::Matches($challenge, '(\w+)="([^"]*)"')) {
            $parameters[$match.Groups[1].Value] = $match.Groups[2].Value
        }
        if (-not $parameters.realm) {
            throw "La registry non ha fornito un endpoint Bearer per l'autenticazione."
        }

        $query = @()
        if ($parameters.service) {
            $query += "service=$([uri]::EscapeDataString($parameters.service))"
        }
        if ($parameters.scope) {
            $query += "scope=$([uri]::EscapeDataString($parameters.scope))"
        }
        $separator = if ($parameters.realm.Contains('?')) { '&' } else { '?' }
        $tokenUri = $parameters.realm
        if ($query.Count -gt 0) {
            $tokenUri += $separator + ($query -join '&')
        }
        $tokenResponse = Invoke-RestMethod -Uri $tokenUri -TimeoutSec 20 -ErrorAction Stop
        $accessToken = if ($tokenResponse.token) { $tokenResponse.token } else { $tokenResponse.access_token }
        if (-not $accessToken) {
            throw 'La registry non ha restituito un token Bearer valido.'
        }

        $Headers.Authorization = "Bearer $accessToken"
        return Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 20 -ErrorAction Stop
    }
}

function Get-RegistryImageConfig {
    param([string]$ImageReference)

    $referenceWithoutDigest = ($ImageReference -split '@', 2)[0]
    $firstSlash = $referenceWithoutDigest.IndexOf('/')
    $firstComponent = if ($firstSlash -ge 0) { $referenceWithoutDigest.Substring(0, $firstSlash) } else { $referenceWithoutDigest }
    if ($firstComponent -match '[.:]' -or $firstComponent -eq 'localhost') {
        $registry = $firstComponent
        $repository = $referenceWithoutDigest.Substring($firstSlash + 1)
    }
    else {
        $registry = 'registry-1.docker.io'
        $repository = $referenceWithoutDigest
        if ($repository.IndexOf('/') -lt 0) {
            $repository = "library/$repository"
        }
    }

    $lastSlash = $repository.LastIndexOf('/')
    $lastColon = $repository.LastIndexOf(':')
    if ($lastColon -gt $lastSlash) {
        $manifestReference = $repository.Substring($lastColon + 1)
        $repository = $repository.Substring(0, $lastColon)
    }
    else {
        $manifestReference = 'latest'
    }
    if ($ImageReference -match '@(?<digest>sha256:[0-9a-f]+)$') {
        $manifestReference = $matches.digest
    }

    $accept = 'application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'
    $headers = @{ Accept = $accept }
    $manifestUri = "https://$registry/v2/$repository/manifests/$manifestReference"
    $manifest = Invoke-RegistryJson -Uri $manifestUri -Headers $headers

    if ($manifest.manifests) {
        $architecture = & docker info --format '{{.Architecture}}' 2>$null
        $architecture = switch ($architecture) {
            'x86_64' { 'amd64' }
            'aarch64' { 'arm64' }
            default { $architecture }
        }
        $platformManifest = $manifest.manifests |
            Where-Object { $_.platform.os -eq 'linux' -and $_.platform.architecture -eq $architecture } |
            Select-Object -First 1
        if ($null -eq $platformManifest) {
            $platformManifest = $manifest.manifests |
                Where-Object { $_.platform.os -eq 'linux' } |
                Select-Object -First 1
        }
        if ($null -eq $platformManifest) {
            throw "Nessun manifesto Linux disponibile per l’immagine $ImageReference."
        }
        $manifest = Invoke-RegistryJson `
            -Uri "https://$registry/v2/$repository/manifests/$($platformManifest.digest)" `
            -Headers $headers
    }

    if (-not $manifest.config.digest) {
        throw "La registry non ha restituito la configurazione dell’immagine $ImageReference."
    }
    $config = Invoke-RegistryJson `
        -Uri "https://$registry/v2/$repository/blobs/$($manifest.config.digest)" `
        -Headers $headers
    return [PSCustomObject]@{
        ConfigDigest = $manifest.config.digest
        Labels       = $config.config.Labels
    }
}

function Get-SourceImageVersion {
    param(
        [string]$Source,
        [string]$ImageReference,
        [string]$ConfigDigest
    )

    if ($Source -notmatch '^https?://github\.com/(?<owner>[^/]+)/(?<repo>[^/#]+)') {
        return 'N/A'
    }
    $owner = $matches.owner
    $repository = $matches.repo -replace '\.git$', ''
    $packageUri = "https://raw.githubusercontent.com/$owner/$repository/main/package.json"
    try {
        $packageResponse = Invoke-WebRequest -Uri $packageUri -TimeoutSec 20 -UseBasicParsing -ErrorAction Stop
        $package = $packageResponse.Content | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        $response = $_.Exception.Response
        if ($response -and [int]$response.StatusCode -eq 404) {
            return 'N/A'
        }
        Write-Warning "Impossibile leggere package.json da $packageUri`: $($_.Exception.Message)"
        return 'N/A'
    }
    if (-not $package.version) {
        return 'N/A'
    }

    $referenceWithoutDigest = ($ImageReference -split '@', 2)[0]
    $lastSlash = $referenceWithoutDigest.LastIndexOf('/')
    $lastColon = $referenceWithoutDigest.LastIndexOf(':')
    if ($lastColon -gt $lastSlash) {
        $versionedImage = $referenceWithoutDigest.Substring(0, $lastColon) + ':' + $package.version
    }
    else {
        $versionedImage = $referenceWithoutDigest + ':' + $package.version
    }

    try {
        $tagConfig = Get-RegistryImageConfig -ImageReference $versionedImage
    }
    catch {
        $response = $_.Exception.Response
        if ($response -or $_.Exception -is [System.Net.Http.HttpRequestException] -or $_.Exception -is [System.Net.WebException]) {
            Write-Warning "Impossibile verificare il tag $versionedImage`: $($_.Exception.Message)"
            return 'N/A'
        }
        throw
    }
    if ($tagConfig.ConfigDigest -eq $ConfigDigest) {
        return ([string]$package.version).Trim()
    }
    return 'N/A'
}

function Get-CachedImageVersion {
    param([string]$ImageId)

    $cachePath = Join-Path $script:AppDirectory 'config\version-cache.json'
    if (-not (Test-Path -LiteralPath $cachePath -PathType Leaf)) {
        return $null
    }

    try {
        $cache = Get-Content -LiteralPath $cachePath -Raw -ErrorAction Stop |
            ConvertFrom-Json -ErrorAction Stop
        $property = $cache.PSObject.Properties[$ImageId]
        if ($null -ne $property -and $property.Value -is [string] -and $property.Value) {
            return $property.Value
        }
    }
    catch {
        Write-Warning "Impossibile leggere la cache delle versioni: $($_.Exception.Message)"
    }
    return $null
}

function Save-CachedImageVersion {
    param(
        [string]$ImageId,
        [string]$Version
    )

    $configDirectory = Join-Path $script:AppDirectory 'config'
    $cachePath = Join-Path $configDirectory 'version-cache.json'
    $lockPath = Join-Path $configDirectory 'version-cache.lock'
    $lockStream = $null
    for ($attempt = 0; $attempt -lt 50 -and $null -eq $lockStream; $attempt++) {
        try {
            $lockStream = [System.IO.File]::Open(
                $lockPath,
                [System.IO.FileMode]::OpenOrCreate,
                [System.IO.FileAccess]::ReadWrite,
                [System.IO.FileShare]::None
            )
        }
        catch [System.IO.IOException] {
            Start-Sleep -Milliseconds 100
        }
    }
    if ($null -eq $lockStream) {
        Write-Warning 'Impossibile acquisire il blocco della cache delle versioni.'
        return
    }

    $temporaryPath = Join-Path $configDirectory ("version-cache_{0}.tmp" -f [guid]::NewGuid().ToString('N'))
    try {
        $cache = @{}
        if (Test-Path -LiteralPath $cachePath -PathType Leaf) {
            try {
                $existingCache = Get-Content -LiteralPath $cachePath -Raw -ErrorAction Stop |
                    ConvertFrom-Json -ErrorAction Stop
                foreach ($property in $existingCache.PSObject.Properties) {
                    if ($property.Value -is [string]) {
                        $cache[$property.Name] = $property.Value
                    }
                }
            }
            catch {
                Write-Warning "Impossibile leggere la cache delle versioni esistente: $($_.Exception.Message)"
            }
        }
        $cache[$ImageId] = $Version
        $json = ConvertTo-Json -InputObject $cache -Depth 4
        [System.IO.File]::WriteAllText(
            $temporaryPath,
            $json + [Environment]::NewLine,
            [System.Text.UTF8Encoding]::new($false)
        )
        Move-Item -LiteralPath $temporaryPath -Destination $cachePath -Force -ErrorAction Stop
    }
    catch {
        Write-Warning "Impossibile salvare la cache delle versioni: $($_.Exception.Message)"
    }
    finally {
        if (Test-Path -LiteralPath $temporaryPath -PathType Leaf) {
            Remove-Item -LiteralPath $temporaryPath -Force
        }
        $lockStream.Dispose()
    }
}

function Get-ImageVersion {
    param(
        [string]$ImageId,
        [string]$ImageReference
    )

    $lastComponent = ($ImageReference -split '/')[-1]
    if ($lastComponent -match ':(?<tag>[^:]+)$' -and $matches.tag -ne 'latest') {
        return $matches.tag
    }

    $localImageId = if ($ImageId -match '^sha256:') {
        $ImageId
    }
    else {
        & docker image inspect $ImageId --format '{{.Id}}' 2>$null
    }
    if ($localImageId -match '^sha256:[0-9a-f]{64}$') {
        $cachedVersion = Get-CachedImageVersion -ImageId $localImageId
        if ($cachedVersion) {
            return $cachedVersion
        }
    }

    $imageToInspect = if ($localImageId -match '^sha256:') { $localImageId } else { $ImageId }
    $labelsJson = & docker image inspect $imageToInspect --format '{{json .Config.Labels}}' 2>$null
    $labels = $null
    if ($LASTEXITCODE -eq 0 -and $labelsJson) {
        $labels = $labelsJson | ConvertFrom-Json -ErrorAction Stop
        $version = Get-VersionFromLabels -Labels $labels
        if ($version) {
            if ($localImageId -match '^sha256:[0-9a-f]{64}$') {
                Save-CachedImageVersion -ImageId $localImageId -Version $version
            }
            return $version
        }
    }

    if ($null -ne $labels -and $labels.'org.opencontainers.image.source' -and $localImageId -match '^sha256:[0-9a-f]{64}$') {
        $version = Get-SourceImageVersion `
            -Source $labels.'org.opencontainers.image.source' `
            -ImageReference $ImageReference `
            -ConfigDigest $localImageId
        if ($version -and $version -ne 'N/A') {
            Save-CachedImageVersion -ImageId $localImageId -Version $version
        }
        return $version
    }
    return 'N/A'
}

function Get-RemoteImageVersion {
    param([string]$ImageReference)

    try {
        $metadata = Get-RegistryImageConfig -ImageReference $ImageReference
    }
    catch {
        $response = $_.Exception.Response
        if ($response -or $_.Exception -is [System.Net.Http.HttpRequestException] -or $_.Exception -is [System.Net.WebException]) {
            Write-Warning "Impossibile leggere la versione remota di $ImageReference`: $($_.Exception.Message)"
            return 'N/A'
        }
        throw
    }

    $version = Get-VersionFromLabels -Labels $metadata.Labels
    if ($version) {
        return $version
    }
    if ($metadata.Labels.'org.opencontainers.image.source') {
        return Get-SourceImageVersion `
            -Source $metadata.Labels.'org.opencontainers.image.source' `
            -ImageReference $ImageReference `
            -ConfigDigest $metadata.ConfigDigest
    }
    return 'N/A'
}

function Get-ImageReleaseType {
    param([string]$ImageReference)

    $referenceWithoutDigest = ($ImageReference -split '@', 2)[0]
    $lastComponent = ($referenceWithoutDigest -split '/')[-1]
    if ($lastComponent -match ':(?<tag>[^:]+)$') {
        $tag = $matches.tag.ToLowerInvariant()
    }
    elseif ($ImageReference -match '@sha256:') {
        return 'custom'
    }
    else {
        $tag = 'latest'
    }

    if (
        $tag -in @('latest', 'stable', 'release', 'lts') -or
        $tag -match '^v?\d+\.\d+(?:\.\d+)?(?:-ls\d+)?$'
    ) {
        return 'stable'
    }
    if ($tag -match '(^|[-_.])(alpha|beta|rc|pre|preview|candidate)([-_.]?\d*)?($|[-_.])') {
        return 'prerelease'
    }
    if ($tag -match '(^|[-_.])(nightly|nightlies|snapshot)([-_.]|$)') {
        return 'nightly'
    }
    if (
        $tag -match '(^|[-_.])(develop|development|dev|edge|main|master)([-_.]|$)'
    ) {
        return 'development'
    }
    return 'custom'
}

function Get-ImageReleaseTypes {
    param([string[]]$Images)

    $releaseTypes = @(
        $Images |
            ForEach-Object { Get-ImageReleaseType -ImageReference $_ } |
            Select-Object -Unique
    )
    return $releaseTypes
}

function Get-ComposeImageReleaseTypes {
    param([string]$ComposeFile)

    $images = @(& docker compose -f $ComposeFile config --images 2>$null)
    if ($LASTEXITCODE -ne 0 -or $images.Count -eq 0) {
        return @()
    }
    return @(Get-ImageReleaseTypes -Images $images)
}

function Get-CurrentImageVersion {
    param([string]$ComposeFile)

    $images = @(& docker compose -f $ComposeFile config --images 2>$null)
    if ($LASTEXITCODE -ne 0 -or $images.Count -eq 0) {
        return 'N/A'
    }
    $images = @($images | Select-Object -Unique)

    $containerIds = @(& docker compose -f $ComposeFile ps --all --quiet 2>$null)
    if ($LASTEXITCODE -ne 0) {
        $containerIds = @()
    }

    $containers = @()
    foreach ($containerId in $containerIds) {
        $details = & docker inspect $containerId --format '{{.Config.Image}};{{.Image}}' 2>$null
        if ($LASTEXITCODE -ne 0) {
            continue
        }
        $parts = $details -split ';', 2
        if ($parts.Count -eq 2) {
            $containers += [PSCustomObject]@{
                ImageReference = $parts[0]
                ImageId        = $parts[1]
            }
        }
    }

    $versions = @()
    foreach ($image in $images) {
        $matchingContainers = @($containers | Where-Object { $_.ImageReference -eq $image })
        if ($matchingContainers.Count -gt 0) {
            foreach ($container in $matchingContainers) {
                $versions += Get-ImageVersion -ImageId $container.ImageId -ImageReference $image
            }
        }
        else {
            $versions += Get-ImageVersion -ImageId $image -ImageReference $image
        }
    }
    $versions = @($versions | Where-Object { $_ -and $_ -ne 'N/A' } | Select-Object -Unique)
    if ($versions.Count -eq 0) {
        return 'N/A'
    }
    return ($versions -join ', ')
}

function Get-UpdateStatus {
    param([string]$ComposeFile)

    $notVerifiable = [PSCustomObject]@{
        Status         = 'Non verificabile'
        CurrentVersion = Get-CurrentImageVersion -ComposeFile $ComposeFile
        NewVersion     = 'N/A'
        ReleaseTypes   = @(Get-ComposeImageReleaseTypes -ComposeFile $ComposeFile)
    }

    $null = & docker info --format '{{.ServerVersion}}' 2>$null
    if ($LASTEXITCODE -ne 0) {
        return $notVerifiable
    }

    $images = @(& docker compose -f $ComposeFile config --images 2>$null)
    if ($LASTEXITCODE -ne 0 -or $images.Count -eq 0) {
        return $notVerifiable
    }
    $images = @($images | Select-Object -Unique)
    $releaseTypes = @(Get-ImageReleaseTypes -Images $images)

    $containerIds = @(& docker compose -f $ComposeFile ps --all --quiet 2>$null)
    if ($LASTEXITCODE -ne 0) {
        return $notVerifiable
    }

    $containers = @()
    $verificationFailed = $false
    foreach ($containerId in $containerIds) {
        $containerDetails = & docker inspect $containerId --format '{{.Config.Image}};{{.Image}}' 2>$null
        if ($LASTEXITCODE -ne 0) {
            $verificationFailed = $true
            continue
        }

        $details = $containerDetails -split ';', 2
        if ($details.Count -ne 2) {
            $verificationFailed = $true
            continue
        }

        $containers += [PSCustomObject]@{
            ImageReference = $details[0]
            ImageId        = $details[1]
        }
    }

    $updateAvailable = $false
    $containerNotRunning = $false
    $currentVersions = @()
    $newVersions = @()

    foreach ($image in $images) {
        $matchingContainers = @($containers | Where-Object { $_.ImageReference -eq $image })
        if ($matchingContainers.Count -gt 0) {
            foreach ($container in $matchingContainers) {
                $currentVersions += Get-ImageVersion -ImageId $container.ImageId -ImageReference $image
            }
        }
        else {
            $currentVersions += Get-ImageVersion -ImageId $image -ImageReference $image
        }

        $remoteOutput = @(& docker buildx imagetools inspect $image 2>$null)
        if ($LASTEXITCODE -ne 0) {
            $verificationFailed = $true
            continue
        }

        $digestLine = $remoteOutput |
            Select-String -Pattern '^\s*Digest:\s*(sha256:[0-9a-f]+)\s*$' |
            Select-Object -First 1
        if ($null -eq $digestLine) {
            $verificationFailed = $true
            continue
        }

        $remoteDigest = $digestLine.Matches[0].Groups[1].Value
        $localImageId = & docker image inspect $image --format '{{.Id}}' 2>$null
        if ($LASTEXITCODE -ne 0) {
            $updateAvailable = $true
            $newVersions += Get-RemoteImageVersion -ImageReference $image
            continue
        }

        $localDigestJson = & docker image inspect $image --format '{{json .RepoDigests}}' 2>$null
        if ($LASTEXITCODE -ne 0) {
            $verificationFailed = $true
            continue
        }

        try {
            $localDigests = @($localDigestJson | ConvertFrom-Json -ErrorAction Stop)
        }
        catch {
            $verificationFailed = $true
            continue
        }

        if ($localDigests.Count -eq 0) {
            $verificationFailed = $true
            continue
        }

        $matchingDigest = $localDigests |
            Where-Object { $_ -match "@$([regex]::Escape($remoteDigest))$" }
        if ($null -eq $matchingDigest) {
            $updateAvailable = $true
            $newVersions += Get-RemoteImageVersion -ImageReference $image
        }

        if ($matchingContainers.Count -eq 0) {
            $containerNotRunning = $true
            continue
        }

        $staleContainers = $matchingContainers | Where-Object { $_.ImageId -ne $localImageId }
        if ($staleContainers) {
            $updateAvailable = $true
            if ($null -ne $matchingDigest) {
                $newVersions += Get-ImageVersion -ImageId $localImageId -ImageReference $image
            }
        }
    }

    $status = 'Nessun aggiornamento'
    if ($updateAvailable) { $status = 'Aggiornamento disponibile' }
    elseif ($verificationFailed) { $status = 'Non verificabile' }
    elseif ($containerNotRunning) { $status = 'Container non avviato' }

    $currentVersions = @($currentVersions | Where-Object { $_ -and $_ -ne 'N/A' } | Select-Object -Unique)
    $newVersions = @($newVersions | Where-Object { $_ -and $_ -ne 'N/A' } | Select-Object -Unique)
    return [PSCustomObject]@{
        Status         = $status
        CurrentVersion = if ($currentVersions.Count -gt 0) { $currentVersions -join ', ' } else { 'N/A' }
        NewVersion     = if ($newVersions.Count -gt 0) { $newVersions -join ', ' } else { 'N/A' }
        ReleaseTypes   = $releaseTypes
    }
}

function Invoke-BackupRetention {
    param([string]$NewBackupPath)

    $backupDirectory = Join-Path $script:AppDirectory 'Backups'
    $backups = @(
        Get-ChildItem -LiteralPath $backupDirectory -Filter 'backup_*.zip' -File -ErrorAction Stop |
            Where-Object { $_.Name -match '^backup_.+_\d{8}_\d{6}(?:_\d+)?\.zip$' }
    )
    if ($BackupRetentionMode -eq 'Days') {
        $cutoff = (Get-Date).AddDays(-$BackupRetentionValue)
        $expiredBackups = @(
            $backups | Where-Object {
                $_.FullName -ne $NewBackupPath -and $_.LastWriteTime -lt $cutoff
            }
        )
    }
    else {
        $orderedBackups = @($backups | Sort-Object LastWriteTime -Descending)
        $expiredBackups = @($orderedBackups | Select-Object -Skip $BackupRetentionValue)
    }

    foreach ($backup in $expiredBackups) {
        Remove-Item -LiteralPath $backup.FullName -Force -ErrorAction Stop
        Write-Host "Backup rimosso in base alla retention: $($backup.Name)"
    }
}

function New-FolderBackup {
    param([System.IO.DirectoryInfo]$Folder)

    $backupDirectory = Join-Path $script:AppDirectory 'Backups'
    New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null

    $timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $backupPath = Join-Path $backupDirectory "backup_$($Folder.Name)_$timestamp.zip"
    $suffix = 1
    while (Test-Path -LiteralPath $backupPath) {
        $backupPath = Join-Path $backupDirectory "backup_$($Folder.Name)_$timestamp`_$suffix.zip"
        $suffix++
    }

    $temporaryDirectory = Join-Path ([System.IO.Path]::GetTempPath()) "docker-manager-backup_$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $temporaryDirectory -ErrorAction Stop | Out-Null
    $locationPushed = $false
    $runningContainers = @()
    $stopAttempted = $false
    $backupError = $null
    $restoreFailed = $false
    try {
        Push-Location $Folder.FullName
        $locationPushed = $true

        $folderSize = (
            Get-ChildItem -LiteralPath $Folder.FullName -File -Recurse -Force -ErrorAction Stop |
                Measure-Object -Property Length -Sum
        ).Sum
        $compressionLevel = [System.IO.Compression.CompressionLevel]::Optimal
        if ($folderSize -gt 500MB) {
            $compressionLevel = [System.IO.Compression.CompressionLevel]::NoCompression
            Write-Host 'Cartella superiore a 500 MB: creo lo ZIP senza compressione per ridurre i tempi.'
        }

        $containerIds = @(& docker compose ps --all --quiet | Where-Object { $_ })
        if ($LASTEXITCODE -ne 0) {
            throw 'Impossibile rilevare i container dello stack con docker compose ps.'
        }
        $runningContainers = @(& docker compose ps --quiet)
        if ($LASTEXITCODE -ne 0) {
            throw 'Impossibile rilevare i container attivi con docker compose ps.'
        }

        $composeContainerIds = @{}
        $mounts = @()
        foreach ($containerId in $containerIds) {
            $containerJson = & docker inspect $containerId --format '{{json .}}' 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $containerJson) {
                throw "Impossibile leggere i mount del container $containerId."
            }
            $container = $containerJson | ConvertFrom-Json -ErrorAction Stop
            $composeContainerIds[$containerId] = $true
            foreach ($mount in $container.Mounts) {
                $mounts += [PSCustomObject]@{
                    Container   = $container.Name.TrimStart('/')
                    Type        = $mount.Type
                    Source      = $mount.Source
                    VolumeName  = $mount.Name
                    Destination = $mount.Destination
                    ReadWrite   = [bool]$mount.RW
                    Included    = $false
                    ArchivePath = $null
                }
            }
        }

        $volumes = @(
            $mounts |
                Where-Object { $_.Type -eq 'volume' -and $_.VolumeName } |
                Group-Object -Property VolumeName |
                ForEach-Object {
                    [PSCustomObject]@{
                        Name                        = $_.Name
                        Mounts                      = @($_.Group)
                        SharedContainers            = @()
                        SharedReadOnlyContainers    = @()
                    }
                }
        )

        foreach ($mount in $mounts) {
            if ($mount.Type -ne 'bind' -or -not $mount.Source) {
                continue
            }
            $sourcePath = $mount.Source
            if ($sourcePath -match '^/run/desktop/mnt/host/(?<drive>[a-zA-Z])/(?<path>.*)$') {
                $sourcePath = "$($matches.drive):\$($matches.path -replace '/', '\')"
            }
            elseif ($sourcePath -match '^/host_mnt/(?<drive>[a-zA-Z])/(?<path>.*)$') {
                $sourcePath = "$($matches.drive):\$($matches.path -replace '/', '\')"
            }
            $sourcePath = [System.IO.Path]::GetFullPath($sourcePath).TrimEnd('\', '/')
            $folderPath = [System.IO.Path]::GetFullPath($Folder.FullName).TrimEnd('\', '/')
            if ($sourcePath.Equals($folderPath, [System.StringComparison]::OrdinalIgnoreCase) -or
                $sourcePath.StartsWith($folderPath + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
                $mount.Included = $true
                $mount.ArchivePath = 'Cartella del progetto inclusa nello ZIP'
            }
            else {
                Write-Warning "Bind mount esterno escluso dal backup: $($mount.Source) -> $($mount.Destination) ($($mount.Container))."
                $mount.ArchivePath = 'Escluso: percorso esterno alla cartella del progetto'
            }
        }

        foreach ($volume in $volumes) {
            $candidateIds = @(& docker ps --all --no-trunc --filter "volume=$($volume.Name)" --quiet)
            if ($LASTEXITCODE -ne 0) {
                throw "Impossibile verificare gli altri container che usano il volume $($volume.Name)."
            }
            foreach ($candidateId in $candidateIds) {
                if ($composeContainerIds.ContainsKey($candidateId)) {
                    continue
                }
                $candidateJson = & docker inspect $candidateId --format '{{json .}}' 2>$null
                if ($LASTEXITCODE -ne 0 -or -not $candidateJson) {
                    throw "Impossibile verificare il container $candidateId che potrebbe usare il volume $($volume.Name)."
                }
                $candidate = $candidateJson | ConvertFrom-Json -ErrorAction Stop
                $candidateVolumeMounts = @(
                    $candidate.Mounts |
                        Where-Object { $_.Type -eq 'volume' -and $_.Name -eq $volume.Name }
                )
                if ($candidateVolumeMounts.Count -eq 0) {
                    continue
                }
                if ($candidate.State.Running) {
                    $readWriteMounts = @($candidateVolumeMounts | Where-Object { $_.RW -ne $false })
                    if ($readWriteMounts.Count -gt 0) {
                        throw "Il volume $($volume.Name) è usato in scrittura dal container attivo $($candidate.Name.TrimStart('/')); arrestalo prima del backup."
                    }
                    $volume.SharedReadOnlyContainers += $candidate.Name.TrimStart('/')
                    Write-Host "Il container $($candidate.Name.TrimStart('/')) usa $($volume.Name) in sola lettura; resta attivo."
                    continue
                }
                $volume.SharedContainers += $candidate.Name.TrimStart('/')
            }
        }

        $backupHelperImage = 'busybox:1.36'
        if ($volumes.Count -gt 0) {
            $null = & docker image inspect $backupHelperImage 2>$null
            if ($LASTEXITCODE -ne 0) {
                Write-Host "Scaricamento dell'immagine helper $backupHelperImage per esportare i volumi..."
                & docker pull $backupHelperImage
                if ($LASTEXITCODE -ne 0) {
                    throw "Impossibile scaricare l'immagine helper $backupHelperImage."
                }
            }
        }

        Write-Host 'Arresto dei container per creare un backup coerente...'
        $stopAttempted = $true
        $stopOutput = & docker compose stop
        $stopExitCode = $LASTEXITCODE
        $stopOutput | Write-Host
        if ($stopExitCode -ne 0) {
            throw 'docker compose stop non riuscito.'
        }

        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        [System.IO.Compression.ZipFile]::CreateFromDirectory(
            $Folder.FullName,
            $backupPath,
            $compressionLevel,
            $true
        )

        Add-Type -AssemblyName System.IO.Compression -ErrorAction Stop
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        $archive = [System.IO.Compression.ZipFile]::Open($backupPath, [System.IO.Compression.ZipArchiveMode]::Update)
        try {
            $archiveRoot = 'docker-manager-data'
            $rootSuffix = 1
            while (@($archive.Entries | Where-Object {
                $_.FullName.Equals($archiveRoot, [System.StringComparison]::OrdinalIgnoreCase) -or
                $_.FullName.StartsWith("$archiveRoot/", [System.StringComparison]::OrdinalIgnoreCase)
            }).Count -gt 0) {
                $archiveRoot = "docker-manager-data_$rootSuffix"
                $rootSuffix++
            }

            for ($volumeIndex = 0; $volumeIndex -lt $volumes.Count; $volumeIndex++) {
                $volume = $volumes[$volumeIndex]
                $safeVolumeName = $volume.Name -replace '[^a-zA-Z0-9._-]', '_'
                $archivePath = "$archiveRoot/volumes/$('{0:D2}' -f ($volumeIndex + 1))_$safeVolumeName.tar.gz"
                $temporaryArchive = Join-Path $temporaryDirectory ("volume_{0:D2}.tar.gz" -f ($volumeIndex + 1))
                $helperContainer = "docker-manager-backup_$([guid]::NewGuid().ToString('N'))"

                try {
                    $helperOutput = & docker run `
                        --name $helperContainer `
                        --network none `
                        --mount "type=volume,source=$($volume.Name),target=/source,readonly" `
                        --entrypoint tar `
                        $backupHelperImage `
                        -czf /tmp/volume.tar.gz -C /source .
                    $helperExitCode = $LASTEXITCODE
                    $helperOutput | Write-Host
                    if ($helperExitCode -ne 0) {
                        throw "Esportazione del volume $($volume.Name) non riuscita."
                    }

                    $copyOutput = & docker cp "${helperContainer}:/tmp/volume.tar.gz" $temporaryArchive
                    $copyExitCode = $LASTEXITCODE
                    $copyOutput | Write-Host
                    if ($copyExitCode -ne 0 -or -not (Test-Path -LiteralPath $temporaryArchive)) {
                        throw "Copia dell'archivio del volume $($volume.Name) non riuscita."
                    }

                    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                        $archive,
                        $temporaryArchive,
                        $archivePath,
                        [System.IO.Compression.CompressionLevel]::NoCompression
                    ) | Out-Null
                    foreach ($mount in $volume.Mounts) {
                        $mount.Included = $true
                        $mount.ArchivePath = $archivePath
                    }
                }
                finally {
                    $removeOutput = & docker rm -f $helperContainer 2>&1
                    $removeExitCode = $LASTEXITCODE
                    if ($removeExitCode -ne 0) {
                        Write-Warning "Impossibile rimuovere il container helper $helperContainer`: $($removeOutput -join ' ')"
                    }
                }
            }

            foreach ($mount in $mounts | Where-Object { $_.Type -notin @('volume', 'bind') }) {
                $mount.ArchivePath = "Escluso: tipo di mount $($mount.Type)"
                Write-Warning "Mount escluso dal backup: $($mount.Container) $($mount.Destination) ($($mount.Type))."
            }

            $manifest = [PSCustomObject]@{
                CreatedAt    = (Get-Date).ToString('o')
                ComposeFolder = $Folder.Name
                Volumes = @(
                    foreach ($volume in $volumes) {
                        [PSCustomObject]@{
                            Name        = $volume.Name
                            ArchivePath = "$archiveRoot/volumes/$('{0:D2}' -f (([array]::IndexOf($volumes, $volume)) + 1))_$($volume.Name -replace '[^a-zA-Z0-9._-]', '_').tar.gz"
                            SharedWithStoppedContainers = @($volume.SharedContainers)
                            SharedReadOnlyContainers = @($volume.SharedReadOnlyContainers)
                            Mounts = @(
                                $volume.Mounts | ForEach-Object {
                                    [PSCustomObject]@{
                                        Container   = $_.Container
                                        Destination = $_.Destination
                                    }
                                }
                            )
                        }
                    }
                )
                OtherMounts = @(
                    $mounts |
                        Where-Object { $_.Type -ne 'volume' } |
                        ForEach-Object {
                            [PSCustomObject]@{
                                Container   = $_.Container
                                Type        = $_.Type
                                Source      = $_.Source
                                Destination = $_.Destination
                                Included    = $_.Included
                                Note        = $_.ArchivePath
                            }
                        }
                )
            }
            $manifestEntry = $archive.CreateEntry("$archiveRoot/manifest.json")
            $manifestStream = $manifestEntry.Open()
            try {
                $manifestWriter = [System.IO.StreamWriter]::new($manifestStream, [System.Text.Encoding]::UTF8)
                try {
                    $manifestWriter.Write(($manifest | ConvertTo-Json -Depth 8))
                }
                finally {
                    $manifestWriter.Dispose()
                }
            }
            finally {
                $manifestStream.Dispose()
            }
        }
        finally {
            $archive.Dispose()
        }
    }
    catch {
        $backupError = $_.Exception.Message
        if (Test-Path -LiteralPath $backupPath) {
            Remove-Item -LiteralPath $backupPath -Force
        }
    }
    finally {
        if ($stopAttempted) {
            foreach ($containerId in $runningContainers) {
                $isRunning = & docker inspect $containerId --format '{{.State.Running}}' 2>$null
                if ($LASTEXITCODE -ne 0) {
                    $restoreFailed = $true
                    continue
                }
                if ($isRunning -eq 'false') {
                    $startOutput = & docker start $containerId
                    $startExitCode = $LASTEXITCODE
                    $startOutput | Write-Host
                    if ($startExitCode -ne 0) {
                        $restoreFailed = $true
                    }
                }
            }
        }
        if ($locationPushed) {
            Pop-Location
        }
        if (Test-Path -LiteralPath $temporaryDirectory) {
            Remove-Item -LiteralPath $temporaryDirectory -Recurse -Force
        }
    }

    if ($restoreFailed) {
        throw "Uno o più container non sono stati riavviati correttamente dopo il backup. $backupError"
    }
    if ($backupError) {
        throw $backupError
    }

    Invoke-BackupRetention -NewBackupPath $backupPath
    return $backupPath
}

function Start-UpdateChecks {
    param([switch]$CurrentOnly)

    $maxConcurrency = [Math]::Min(3, $script:composeFiles.Count)
    if ($maxConcurrency -lt 1) {
        return
    }

    $pool = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspacePool(1, $maxConcurrency)
    $tasks = New-Object 'System.Collections.Generic.List[object]'
    $functionDefinitions = @(
        "function Get-VersionFromLabels {`n$((Get-Command Get-VersionFromLabels -CommandType Function).Definition)`n}"
        "function Get-ImageReleaseType {`n$((Get-Command Get-ImageReleaseType -CommandType Function).Definition)`n}"
        "function Get-ImageReleaseTypes {`n$((Get-Command Get-ImageReleaseTypes -CommandType Function).Definition)`n}"
        "function Invoke-RegistryJson {`n$((Get-Command Invoke-RegistryJson -CommandType Function).Definition)`n}"
        "function Get-RegistryImageConfig {`n$((Get-Command Get-RegistryImageConfig -CommandType Function).Definition)`n}"
        "function Get-SourceImageVersion {`n$((Get-Command Get-SourceImageVersion -CommandType Function).Definition)`n}"
        "function Get-ImageVersion {`n$((Get-Command Get-ImageVersion -CommandType Function).Definition)`n}"
        "function Get-CurrentImageVersion {`n$((Get-Command Get-CurrentImageVersion -CommandType Function).Definition)`n}"
        "function Get-RemoteImageVersion {`n$((Get-Command Get-RemoteImageVersion -CommandType Function).Definition)`n}"
        "function Get-UpdateStatus {`n$((Get-Command Get-UpdateStatus -CommandType Function).Definition)`n}"
    ) -join "`n"
    $runspaceScript = @'
param([string]$ComposeFile)
__FUNCTION_DEFINITIONS__
__CHECK_COMMAND__
'@
    $runspaceScript = $runspaceScript.Replace('__FUNCTION_DEFINITIONS__', $functionDefinitions)
    $checkCommand = if ($CurrentOnly) {
        'Get-CurrentImageVersion -ComposeFile $ComposeFile'
    }
    else {
        'Get-UpdateStatus -ComposeFile $ComposeFile'
    }
    $runspaceScript = $runspaceScript.Replace('__CHECK_COMMAND__', $checkCommand)

    try {
        $pool.Open()
        foreach ($composeFile in $script:composeFiles) {
            $powerShell = [System.Management.Automation.PowerShell]::Create()
            $powerShell.RunspacePool = $pool
            $null = $powerShell.AddScript($runspaceScript).AddArgument($composeFile)
            $task = [PSCustomObject]@{
                ComposeFile = $composeFile
                PowerShell  = $powerShell
                Handle      = $null
                CurrentOnly = $CurrentOnly.IsPresent
            }
            $tasks.Add($task)
            $task.Handle = $powerShell.BeginInvoke()
        }

        $script:checkRunspacePool = $pool
        $script:checkTasks = $tasks
        $script:checkIsCurrentOnly = $CurrentOnly.IsPresent
    }
    catch {
        foreach ($task in $tasks) {
            if ($null -ne $task.Handle -and -not $task.Handle.IsCompleted) {
                $task.PowerShell.Stop()
            }
            $task.PowerShell.Dispose()
        }
        if ($pool.RunspacePoolStateInfo.State -ne 'Closed') {
            $pool.Close()
        }
        $pool.Dispose()
        throw
    }
}

function Update-CheckJob {
    if ($null -eq $script:checkRunspacePool) {
        return $false
    }

    $updated = $false
    $pendingTasks = New-Object 'System.Collections.Generic.List[object]'
    foreach ($task in $script:checkTasks) {
        if (-not $task.Handle.IsCompleted) {
            $pendingTasks.Add($task)
            continue
        }

        try {
            $results = @($task.PowerShell.EndInvoke($task.Handle))
            foreach ($warning in $task.PowerShell.Streams.Warning) {
                Write-Warning $warning.Message
            }
            foreach ($errorRecord in $task.PowerShell.Streams.Error) {
                Write-Warning "Verifica non riuscita per $($task.ComposeFile): $($errorRecord.Exception.Message)"
            }
            if ($results.Count -gt 0) {
                if ($task.CurrentOnly) {
                    $status = $script:updateStatuses[$task.ComposeFile]
                    $script:updateStatuses[$task.ComposeFile] = [PSCustomObject]@{
                        Status         = $status.Status
                        CurrentVersion = if ($results[-1]) { [string]$results[-1] } else { 'N/A' }
                        NewVersion     = $status.NewVersion
                    }
                }
                else {
                    $script:updateStatuses[$task.ComposeFile] = $results[-1]
                }
            }
            else {
                $status = $script:updateStatuses[$task.ComposeFile]
                if ($task.CurrentOnly) {
                    $script:updateStatuses[$task.ComposeFile] = [PSCustomObject]@{
                        Status         = $status.Status
                        CurrentVersion = 'N/A'
                        NewVersion     = $status.NewVersion
                    }
                }
                else {
                    $script:updateStatuses[$task.ComposeFile] = [PSCustomObject]@{
                        Status         = 'Non verificabile'
                        CurrentVersion = $status.CurrentVersion
                        NewVersion     = 'N/A'
                    }
                }
            }
        }
        catch {
            Write-Warning "Verifica non riuscita per $($task.ComposeFile): $($_.Exception.Message)"
            $status = $script:updateStatuses[$task.ComposeFile]
            if ($task.CurrentOnly) {
                $script:updateStatuses[$task.ComposeFile] = [PSCustomObject]@{
                    Status         = $status.Status
                    CurrentVersion = 'N/A'
                    NewVersion     = $status.NewVersion
                }
            }
            else {
                $script:updateStatuses[$task.ComposeFile] = [PSCustomObject]@{
                    Status         = 'Non verificabile'
                    CurrentVersion = $status.CurrentVersion
                    NewVersion     = 'N/A'
                }
            }
        }
        finally {
            $task.PowerShell.Dispose()
        }
        $updated = $true
    }

    $script:checkTasks = $pendingTasks
    if ($pendingTasks.Count -eq 0) {
        $script:checkRunspacePool.Close()
        $script:checkRunspacePool.Dispose()
        $script:checkRunspacePool = $null
        if (-not $script:checkIsCurrentOnly) {
            $script:hasCompletedUpdateScan = $true
        }
        $script:checkIsCurrentOnly = $false
        $updated = $true
    }

    return $updated
}

function Show-MainMenu {
    Clear-Host
    Write-Host 'Seleziona una cartella:'

    for ($index = 0; $index -lt $script:folders.Count; $index++) {
        $folder = $script:folders[$index]
        $composeFile = Join-Path $folder.FullName 'docker-compose.yml'
        $status = $script:updateStatuses[$composeFile]
        $statusText = if ($status -is [string]) { $status } else { $status.Status }
        $versionDetails = ''
        if ($status -isnot [string]) {
            $currentVersion = if ($status.CurrentVersion -eq 'N/A') { 'N/D' } else { $status.CurrentVersion }
            $versionDetails = " (attuale: $currentVersion)"
            if ($status.NewVersion -ne 'N/A') {
                $versionDetails += " (nuova: $($status.NewVersion))"
            }
            elseif ($statusText -eq 'Aggiornamento disponibile') {
                $versionDetails += ' (nuova: N/D)'
            }
        }
        $label = "[$($index + 1)] $($folder.Name)$versionDetails"

        if ($statusText -eq 'Nessun aggiornamento') {
            Write-Host "$label - $statusText" -ForegroundColor Green
        }
        elseif ($statusText -eq 'Aggiornamento disponibile') {
            Write-Host "$label - $statusText" -ForegroundColor Yellow
        }
        elseif ($statusText) {
            Write-Host "$label - $statusText" -ForegroundColor DarkGray
        }
        else {
            Write-Host $label
        }
    }

    if ($null -ne $script:checkRunspacePool) {
        Write-Host '[V] Verifica aggiornamenti (in corso)'
    }
    else {
        Write-Host '[V] Verifica aggiornamenti'
    }
    Write-Host '[A] Aggiorna tutti (dopo V)'
    Write-Host '[X] Esci'
}

function Read-MenuSelection {
    if ([Console]::IsInputRedirected) {
        $selection = Read-Host 'Scelta'
        if ($null -eq $selection) {
            return $null
        }
        return $selection.Trim()
    }

    $inputBuffer = ''
    Write-Host 'Scelta: ' -NoNewline
    while ($true) {
        if (Update-CheckJob) {
            Show-MainMenu
            Write-Host "Scelta: $inputBuffer" -NoNewline
        }

        if ([Console]::KeyAvailable) {
            $key = [Console]::ReadKey($true)
            if ($key.Key -eq 'Enter') {
                Write-Host ''
                return $inputBuffer
            }
            if ($key.Key -eq 'Backspace') {
                if ($inputBuffer.Length -gt 0) {
                    $inputBuffer = $inputBuffer.Substring(0, $inputBuffer.Length - 1)
                    Write-Host "`b `b" -NoNewline
                }
            }
            elseif ($key.KeyChar -match '^[0-9aAvVxX]$') {
                $inputBuffer += $key.KeyChar
                Write-Host $key.KeyChar -NoNewline
            }
        }
        else {
            Start-Sleep -Milliseconds 150
        }
    }
}

function Get-ComposeProjects {
    if (-not (Test-Path -LiteralPath $script:ContainersDirectory -PathType Container)) {
        throw "La cartella dei container non esiste: $script:ContainersDirectory"
    }

    $excludedPaths = @(
        [System.IO.Path]::GetFullPath((Join-Path $script:AppDirectory 'config')).TrimEnd('\', '/')
        [System.IO.Path]::GetFullPath((Join-Path $script:AppDirectory 'logs')).TrimEnd('\', '/')
        $script:ExcludedDirectories
    )
    return @(
        Get-ChildItem -LiteralPath $script:ContainersDirectory -Directory -ErrorAction Stop |
            Where-Object {
                $candidatePath = [System.IO.Path]::GetFullPath($_.FullName).TrimEnd('\', '/')
                $isExcluded = $excludedPaths | Where-Object {
                    $_.Equals($candidatePath, [System.StringComparison]::OrdinalIgnoreCase)
                }
                -not $isExcluded -and
                    (Test-Path -LiteralPath (Join-Path $_.FullName 'docker-compose.yml'))
            } |
            Sort-Object Name
    )
}

function Get-EngineProject {
    if (-not $ProjectDirectory) {
        throw 'È necessario specificare la cartella del progetto.'
    }

    $projectPath = [System.IO.Path]::GetFullPath($ProjectDirectory).TrimEnd('\', '/')
    $project = Get-ComposeProjects |
        Where-Object {
            [System.IO.Path]::GetFullPath($_.FullName).TrimEnd('\', '/').Equals(
                $projectPath,
                [System.StringComparison]::OrdinalIgnoreCase
            )
        } |
        Select-Object -First 1
    if ($null -eq $project) {
        throw "Il progetto non appartiene alla cartella configurata o non contiene docker-compose.yml: $ProjectDirectory"
    }
    return $project
}

function Write-EngineResult {
    param([hashtable]$Result)

    $json = $Result | ConvertTo-Json -Depth 12 -Compress
    Write-Output "DOCKER_MANAGER_RESULT=$json"
}

function Invoke-EngineMode {
    if ($Mode -eq 'Scan') {
        $projects = @(
            Get-ComposeProjects | ForEach-Object {
                [PSCustomObject]@{
                    Name = $_.Name
                    Directory = $_.FullName
                    ComposeFile = Join-Path $_.FullName 'docker-compose.yml'
                }
            }
        )
        Write-EngineResult -Result @{ ok = $true; data = $projects }
        return
    }

    $project = Get-EngineProject
    $composeFile = Join-Path $project.FullName 'docker-compose.yml'
    switch ($Mode) {
        'Current' {
            $data = [PSCustomObject]@{
                Status = 'Non verificato'
                CurrentVersion = Get-CurrentImageVersion -ComposeFile $composeFile
                NewVersion = 'N/A'
                ReleaseTypes = @(Get-ComposeImageReleaseTypes -ComposeFile $composeFile)
            }
        }
        'Check' {
            $data = Get-UpdateStatus -ComposeFile $composeFile
        }
        'Backup' {
            $data = [PSCustomObject]@{
                BackupPath = New-FolderBackup -Folder $project
            }
        }
        { $_ -in @('Up', 'Detached', 'Stop', 'Update') } {
            Push-Location $project.FullName
            try {
                if ($Mode -eq 'Up') {
                    Write-Host 'Esecuzione: docker compose up'
                    & docker compose up
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker compose up non riuscito (codice $exitCode)."
                    }
                }
                elseif ($Mode -eq 'Detached') {
                    Write-Host 'Esecuzione: docker compose up -d'
                    & docker compose up -d
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker compose up -d non riuscito (codice $exitCode)."
                    }
                }
                elseif ($Mode -eq 'Stop') {
                    Write-Host 'Esecuzione: docker compose stop'
                    & docker compose stop
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker compose stop non riuscito (codice $exitCode)."
                    }
                }
                else {
                    Write-Host '[1/3] Scaricamento nuove immagini...'
                    & docker compose pull
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker compose pull non riuscito (codice $exitCode)."
                    }

                    Write-Host '[2/3] Ricreazione container...'
                    & docker compose up -d
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker compose up -d non riuscito (codice $exitCode)."
                    }

                    Write-Host '[3/3] Pulizia immagini non utilizzate...'
                    & docker image prune -f
                    $exitCode = $LASTEXITCODE
                    if ($exitCode -ne 0) {
                        throw "docker image prune -f non riuscito (codice $exitCode)."
                    }
                    $data = Get-UpdateStatus -ComposeFile $composeFile
                }
            }
            finally {
                Pop-Location
            }

            if ($Mode -in @('Up', 'Detached', 'Stop')) {
                $data = [PSCustomObject]@{
                    Status = 'Non verificato'
                    CurrentVersion = Get-CurrentImageVersion -ComposeFile $composeFile
                    NewVersion = 'N/A'
                }
            }
        }
    }
    Write-EngineResult -Result @{ ok = $true; data = $data }
}

if ($Mode -ne 'Interactive') {
    try {
        Invoke-EngineMode
        exit 0
    }
    catch {
        Write-EngineResult -Result @{ ok = $false; error = $_.Exception.Message }
        exit 1
    }
}

$script:folders = @(
    Get-ComposeProjects
)
$script:composeFiles = @(
    $script:folders | ForEach-Object {
        Join-Path $_.FullName 'docker-compose.yml'
    }
)
$script:updateStatuses = @{}
foreach ($composeFile in $script:composeFiles) {
    $script:updateStatuses[$composeFile] = [PSCustomObject]@{
        Status         = 'Non verificato'
        CurrentVersion = 'Verifica in corso'
        NewVersion     = 'N/A'
    }
}
$script:checkRunspacePool = $null
$script:checkIsCurrentOnly = $false
$script:hasCompletedUpdateScan = $false
$script:checkTasks = New-Object 'System.Collections.Generic.List[object]'

if ($script:composeFiles.Count -gt 0) {
    try {
        Start-UpdateChecks -CurrentOnly
    }
    catch {
        foreach ($composeFile in $script:composeFiles) {
            $script:updateStatuses[$composeFile] = [PSCustomObject]@{
                Status         = 'Non verificabile'
                CurrentVersion = 'N/A'
                NewVersion     = 'N/A'
            }
        }
        Write-Warning "Impossibile avviare la verifica asincrona delle versioni: $($_.Exception.Message)"
    }
}

try {
    while ($true) {
        Update-CheckJob | Out-Null
        Show-MainMenu
        $selection = Read-MenuSelection
        if (Update-CheckJob) {
            Show-MainMenu
        }
        if ($null -eq $selection) {
            break
        }

        $selection = $selection.Trim().ToUpperInvariant()
        if ($selection -eq 'X') {
            break
        }

        if ($selection -eq 'V') {
            if ($null -ne $script:checkRunspacePool) {
                Write-Host 'La verifica è già in corso.'
                Start-Sleep -Seconds 1
                continue
            }

            foreach ($composeFile in $script:composeFiles) {
                $currentVersion = $script:updateStatuses[$composeFile].CurrentVersion
                $script:updateStatuses[$composeFile] = [PSCustomObject]@{
                    Status         = 'Verifica in corso'
                    CurrentVersion = $currentVersion
                    NewVersion     = 'N/A'
                }
            }

            $script:hasCompletedUpdateScan = $false
            try {
                Start-UpdateChecks
            }
            catch {
                foreach ($composeFile in $script:composeFiles) {
                    $currentVersion = $script:updateStatuses[$composeFile].CurrentVersion
                    $script:updateStatuses[$composeFile] = [PSCustomObject]@{
                        Status         = 'Non verificabile'
                        CurrentVersion = $currentVersion
                        NewVersion     = 'N/A'
                    }
                }
                Write-Host "Impossibile avviare la verifica: $($_.Exception.Message)" -ForegroundColor Red
                Read-Host 'Premi Invio per continuare' | Out-Null
            }
            continue
        }

        $updateAll = $selection -eq 'A'
        if ($updateAll) {
            if ($script:folders.Count -eq 0) {
                Write-Host 'Nessuna cartella da aggiornare.' -ForegroundColor Yellow
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            if ($null -ne $script:checkRunspacePool) {
                Write-Host 'La verifica avviata con V è ancora in corso. Attendi il completamento prima di usare A.' -ForegroundColor Yellow
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            if (-not $script:hasCompletedUpdateScan) {
                Write-Host 'Prima di usare A, esegui V e attendi il completamento della scansione.' -ForegroundColor Yellow
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            $script:hasCompletedUpdateScan = $false
            $selectedFolders = @(
                $script:folders | Where-Object {
                    $composeFile = Join-Path $_.FullName 'docker-compose.yml'
                    $status = $script:updateStatuses[$composeFile]
                    $statusText = if ($status -is [string]) { $status } else { $status.Status }
                    $statusText -eq 'Aggiornamento disponibile'
                }
            )
            if ($selectedFolders.Count -eq 0) {
                Write-Host 'Nessun aggiornamento disponibile nelle cartelle scansionate.' -ForegroundColor Green
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            Write-Host 'Cartelle con aggiornamenti disponibili:'
            foreach ($folder in $selectedFolders) {
                Write-Host "- $($folder.Name)"
            }

            $action = 'Update'
            while ($true) {
                $backupChoice = Read-Host 'Creare un backup ZIP per tutte le cartelle da aggiornare? (S/N)'
                if ($null -eq $backupChoice) {
                    break
                }

                $backupChoice = $backupChoice.Trim().ToUpperInvariant()
                if ($backupChoice -in @('S', 'SI', 'N', 'NO')) {
                    break
                }
                Write-Host 'Inserisci S oppure N.' -ForegroundColor Yellow
            }

            if ($backupChoice -notin @('S', 'SI', 'N', 'NO')) {
                Write-Host 'Aggiornamento annullato.' -ForegroundColor Yellow
                Read-Host 'Premi Invio per tornare alla lista delle cartelle' | Out-Null
                continue
            }
            $backupAll = $backupChoice -in @('S', 'SI')
        }
        else {
            $selectedNumber = 0
            if (-not [int]::TryParse($selection, [ref]$selectedNumber)) {
                Write-Host 'Scelta non valida.' -ForegroundColor Red
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            if ($selectedNumber -lt 1 -or $selectedNumber -gt $script:folders.Count) {
                Write-Host 'Scelta non valida.' -ForegroundColor Red
                Read-Host 'Premi Invio per continuare' | Out-Null
                continue
            }

            $selectedFolder = $script:folders[$selectedNumber - 1]
            $action = $null
            while ($null -eq $action) {
                Clear-Host
                Write-Host "Cartella selezionata: $($selectedFolder.Name)"
                Write-Host '[1] docker compose up'
                Write-Host '[2] docker compose up -d'
                Write-Host '[3] Aggiorna immagine, ricrea il container e pulisci'
                Write-Host '[4] Verifica aggiornamenti per questa cartella'
                Write-Host '[0] Torna alla lista'
                $actionSelection = Read-Host 'Scelta'
                if ($null -eq $actionSelection) {
                    $action = 'Back'
                    break
                }
                $actionSelection = $actionSelection.Trim()

                switch ($actionSelection) {
                    '0' { $action = 'Back' }
                    '1' { $action = 'Up' }
                    '2' { $action = 'Detached' }
                    '3' { $action = 'Update' }
                    '4' { $action = 'Check' }
                    default {
                        Write-Host 'Scelta non valida.' -ForegroundColor Red
                        Read-Host 'Premi Invio per continuare' | Out-Null
                    }
                }
            }

            if ($action -eq 'Back') {
                continue
            }

            $selectedFolders = @($selectedFolder)
        }

        if ($action -eq 'Check') {
            $composeFile = Join-Path $selectedFolder.FullName 'docker-compose.yml'
            Write-Host "Verifica aggiornamenti per $($selectedFolder.Name)..."
            $status = Get-UpdateStatus -ComposeFile $composeFile
            $script:updateStatuses[$composeFile] = $status

            if ($status.Status -eq 'Nessun aggiornamento') {
                Write-Host $status.Status -ForegroundColor Green
            }
            elseif ($status.Status -eq 'Aggiornamento disponibile') {
                Write-Host $status.Status -ForegroundColor Yellow
            }
            else {
                Write-Host $status.Status -ForegroundColor DarkGray
            }
            $currentVersion = if ($status.CurrentVersion -eq 'N/A') { 'N/D' } else { $status.CurrentVersion }
            Write-Host "Versione attuale: $currentVersion"
            if ($status.NewVersion -ne 'N/A') {
                Write-Host "Nuova versione: $($status.NewVersion)"
            }
            elseif ($status.Status -eq 'Aggiornamento disponibile') {
                Write-Host 'Nuova versione: N/D'
            }

            Read-Host 'Premi Invio per tornare alla lista delle cartelle' | Out-Null
            continue
        }

        if ($null -ne $script:checkRunspacePool) {
            Write-Host 'Attendo il completamento della verifica prima di proseguire...'
            while ($null -ne $script:checkRunspacePool) {
                Update-CheckJob | Out-Null
                if ($null -ne $script:checkRunspacePool) {
                    Start-Sleep -Milliseconds 150
                }
            }
        }
        $script:hasCompletedUpdateScan = $false

        foreach ($selectedFolder in $selectedFolders) {
            if ($action -eq 'Update') {
                if ($updateAll -and $backupAll) {
                    $backupChoice = 'S'
                }
                else {
                    while ($true) {
                        if ($updateAll) {
                            $prompt = "Creare un backup ZIP per $($selectedFolder.Name)? (S/N)"
                        }
                        else {
                            $prompt = 'Creare prima un backup ZIP completo della cartella? (S/N)'
                        }
                        $backupChoice = Read-Host $prompt
                        if ($null -eq $backupChoice) {
                            break
                        }

                        $backupChoice = $backupChoice.Trim().ToUpperInvariant()
                        if ($backupChoice -in @('S', 'SI', 'N', 'NO')) {
                            break
                        }
                        Write-Host 'Inserisci S oppure N.' -ForegroundColor Yellow
                    }
                }

                if ($backupChoice -notin @('S', 'SI', 'N', 'NO')) {
                    Write-Host 'Aggiornamento annullato.' -ForegroundColor Yellow
                    break
                }

                if ($backupChoice -in @('S', 'SI')) {
                    Write-Host "Creazione backup ZIP completo per $($selectedFolder.Name)..."
                    try {
                        $backupPath = New-FolderBackup -Folder $selectedFolder
                        Write-Host "Backup creato: $backupPath" -ForegroundColor Green
                    }
                    catch {
                        Write-Host "Backup o ripristino dei container non riuscito; aggiornamento di $($selectedFolder.Name) annullato: $($_.Exception.Message)" -ForegroundColor Red
                        continue
                    }
                }
            }

            Push-Location $selectedFolder.FullName
            try {
                if ($action -eq 'Up') {
                    Write-Host 'Esecuzione: docker compose up'
                    & docker compose up
                    if ($LASTEXITCODE -eq 0) {
                        Write-Host 'Comando completato.'
                    }
                    else {
                        Write-Host 'Errore durante docker compose up.' -ForegroundColor Red
                    }
                }
                elseif ($action -eq 'Detached') {
                    Write-Host 'Esecuzione: docker compose up -d'
                    & docker compose up -d
                    if ($LASTEXITCODE -eq 0) {
                        Write-Host 'Container avviati/ricreati in background.'
                    }
                    else {
                        Write-Host 'Errore durante docker compose up -d.' -ForegroundColor Red
                    }
                }
                else {
                    Write-Host '[1/3] Scaricamento nuove immagini...'
                    & docker compose pull
                    if ($LASTEXITCODE -ne 0) {
                        Write-Host 'Errore durante docker compose pull.' -ForegroundColor Red
                    }
                    else {
                        Write-Host '[2/3] Ricreazione container...'
                        & docker compose up -d
                        if ($LASTEXITCODE -ne 0) {
                            Write-Host 'Errore durante docker compose up -d.' -ForegroundColor Red
                        }
                        else {
                            Write-Host '[3/3] Pulizia immagini non utilizzate...'
                            & docker image prune -f
                            if ($LASTEXITCODE -eq 0) {
                                Write-Host 'Aggiornamento completato con successo.'
                            }
                            else {
                                Write-Host 'Errore durante la pulizia delle immagini.' -ForegroundColor Red
                            }
                        }
                    }
                }
            }
            finally {
                Pop-Location
            }

            if ($action -in @('Up', 'Detached')) {
                $composeFile = Join-Path $selectedFolder.FullName 'docker-compose.yml'
                $script:updateStatuses[$composeFile] = [PSCustomObject]@{
                    Status         = 'Non verificato'
                    CurrentVersion = Get-CurrentImageVersion -ComposeFile $composeFile
                    NewVersion     = 'N/A'
                }
            }

            if ($action -eq 'Update') {
                $composeFile = Join-Path $selectedFolder.FullName 'docker-compose.yml'
                Write-Host "Verifica aggiornamenti per $($selectedFolder.Name)..."
                $status = Get-UpdateStatus -ComposeFile $composeFile
                $script:updateStatuses[$composeFile] = $status

                if ($status.Status -eq 'Nessun aggiornamento') {
                    Write-Host $status.Status -ForegroundColor Green
                }
                elseif ($status.Status -eq 'Aggiornamento disponibile') {
                    Write-Host $status.Status -ForegroundColor Yellow
                }
                else {
                    Write-Host $status.Status -ForegroundColor DarkGray
                }
                $currentVersion = if ($status.CurrentVersion -eq 'N/A') { 'N/D' } else { $status.CurrentVersion }
                Write-Host "Versione attuale: $currentVersion"
                if ($status.NewVersion -ne 'N/A') {
                    Write-Host "Nuova versione: $($status.NewVersion)"
                }
                elseif ($status.Status -eq 'Aggiornamento disponibile') {
                    Write-Host 'Nuova versione: N/D'
                }
            }
        }

        Write-Host ''
        Read-Host 'Premi Invio per tornare alla lista delle cartelle' | Out-Null
    }
}
finally {
    if ($null -ne $script:checkRunspacePool) {
        foreach ($task in $script:checkTasks) {
            if (-not $task.Handle.IsCompleted) {
                $task.PowerShell.Stop()
            }
            $task.PowerShell.Dispose()
        }
        $script:checkRunspacePool.Close()
        $script:checkRunspacePool.Dispose()
    }
}

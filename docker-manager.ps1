function Get-UpdateStatus {
    param([string]$ComposeFile)

    $null = & docker info --format '{{.ServerVersion}}' 2>$null
    if ($LASTEXITCODE -ne 0) {
        return 'Non verificabile'
    }

    $images = @(& docker compose -f $ComposeFile config --images 2>$null)
    if ($LASTEXITCODE -ne 0 -or $images.Count -eq 0) {
        return 'Non verificabile'
    }

    $containerIds = @(& docker compose -f $ComposeFile ps --all --quiet 2>$null)
    if ($LASTEXITCODE -ne 0) {
        return 'Non verificabile'
    }

    $containers = @()
    $verificationFailed = $false
    foreach ($containerId in $containerIds) {
        $containerDetails = & docker inspect $containerId --format '{{.Config.Image}}|{{.Image}}' 2>$null
        if ($LASTEXITCODE -ne 0) {
            $verificationFailed = $true
            continue
        }

        $details = $containerDetails -split '\|', 2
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

    foreach ($image in $images) {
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
        }

        $matchingContainers = @($containers | Where-Object { $_.ImageReference -eq $image })
        if ($matchingContainers.Count -eq 0) {
            $containerNotRunning = $true
            continue
        }

        $staleContainers = $matchingContainers | Where-Object { $_.ImageId -ne $localImageId }
        if ($staleContainers) {
            $updateAvailable = $true
        }
    }

    if ($updateAvailable) {
        return 'Aggiornamento disponibile'
    }
    if ($verificationFailed) {
        return 'Non verificabile'
    }
    if ($containerNotRunning) {
        return 'Container non avviato'
    }
    return 'Nessun aggiornamento'
}

function New-FolderBackup {
    param([System.IO.DirectoryInfo]$Folder)

    $backupDirectory = Join-Path $PSScriptRoot 'Backups'
    New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null

    $timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $backupPath = Join-Path $backupDirectory "backup_$($Folder.Name)_$timestamp.zip"
    $suffix = 1
    while (Test-Path -LiteralPath $backupPath) {
        $backupPath = Join-Path $backupDirectory "backup_$($Folder.Name)_$timestamp`_$suffix.zip"
        $suffix++
    }

    Push-Location $Folder.FullName
    $runningContainers = @()
    $stopAttempted = $false
    $backupError = $null
    $restoreFailed = $false
    try {
        $folderSize = (
            Get-ChildItem -LiteralPath $Folder.FullName -File -Recurse -Force -ErrorAction Stop |
                Measure-Object -Property Length -Sum
        ).Sum
        $compressionLevel = [System.IO.Compression.CompressionLevel]::Optimal
        if ($folderSize -gt 500MB) {
            $compressionLevel = [System.IO.Compression.CompressionLevel]::NoCompression
            Write-Host 'Cartella superiore a 500 MB: creo lo ZIP senza compressione per ridurre i tempi.'
        }

        $runningContainers = @(& docker compose ps --quiet)
        if ($LASTEXITCODE -ne 0) {
            throw 'Impossibile rilevare i container attivi con docker compose ps.'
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
        Pop-Location
    }

    if ($restoreFailed) {
        throw "Uno o più container non sono stati riavviati correttamente dopo il backup. $backupError"
    }
    if ($backupError) {
        throw $backupError
    }

    return $backupPath
}

function Start-UpdateChecks {
    $maxConcurrency = [Math]::Min(3, $script:composeFiles.Count)
    if ($maxConcurrency -lt 1) {
        return
    }

    $pool = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspacePool(1, $maxConcurrency)
    $tasks = New-Object 'System.Collections.Generic.List[object]'
    $functionDefinition = (Get-Command Get-UpdateStatus -CommandType Function).Definition
    $runspaceScript = @'
param([string]$ComposeFile)
function Get-UpdateStatus {
__FUNCTION_BODY__
}
Get-UpdateStatus -ComposeFile $ComposeFile
'@
    $runspaceScript = $runspaceScript.Replace('__FUNCTION_BODY__', $functionDefinition)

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
            }
            $tasks.Add($task)
            $task.Handle = $powerShell.BeginInvoke()
        }

        $script:checkRunspacePool = $pool
        $script:checkTasks = $tasks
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
            if ($results.Count -gt 0) {
                $script:updateStatuses[$task.ComposeFile] = [string]$results[-1]
            }
            else {
                $script:updateStatuses[$task.ComposeFile] = 'Non verificabile'
            }
        }
        catch {
            $script:updateStatuses[$task.ComposeFile] = 'Non verificabile'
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
        $script:hasCompletedUpdateScan = $true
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
        $label = "[$($index + 1)] $($folder.Name)"

        if ($status -eq 'Nessun aggiornamento') {
            Write-Host "$label - $status" -ForegroundColor Green
        }
        elseif ($status -eq 'Aggiornamento disponibile') {
            Write-Host "$label - $status" -ForegroundColor Yellow
        }
        elseif ($status) {
            Write-Host "$label - $status" -ForegroundColor DarkGray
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

$script:folders = @(
    Get-ChildItem -LiteralPath $PSScriptRoot -Directory |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'docker-compose.yml') } |
        Sort-Object Name
)
$script:composeFiles = @(
    $script:folders | ForEach-Object {
        Join-Path $_.FullName 'docker-compose.yml'
    }
)
$script:updateStatuses = @{}
foreach ($composeFile in $script:composeFiles) {
    $script:updateStatuses[$composeFile] = 'Non verificato'
}
$script:checkRunspacePool = $null
$script:hasCompletedUpdateScan = $false
$script:checkTasks = New-Object 'System.Collections.Generic.List[object]'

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
                $script:updateStatuses[$composeFile] = 'Verifica in corso'
            }

            $script:hasCompletedUpdateScan = $false
            try {
                Start-UpdateChecks
            }
            catch {
                foreach ($composeFile in $script:composeFiles) {
                    $script:updateStatuses[$composeFile] = 'Non verificabile'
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
                    $script:updateStatuses[$composeFile] -eq 'Aggiornamento disponibile'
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

            if ($status -eq 'Nessun aggiornamento') {
                Write-Host $status -ForegroundColor Green
            }
            elseif ($status -eq 'Aggiornamento disponibile') {
                Write-Host $status -ForegroundColor Yellow
            }
            else {
                Write-Host $status -ForegroundColor DarkGray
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

            if ($action -eq 'Update') {
                $composeFile = Join-Path $selectedFolder.FullName 'docker-compose.yml'
                Write-Host "Verifica aggiornamenti per $($selectedFolder.Name)..."
                $status = Get-UpdateStatus -ComposeFile $composeFile
                $script:updateStatuses[$composeFile] = $status

                if ($status -eq 'Nessun aggiornamento') {
                    Write-Host $status -ForegroundColor Green
                }
                elseif ($status -eq 'Aggiornamento disponibile') {
                    Write-Host $status -ForegroundColor Yellow
                }
                else {
                    Write-Host $status -ForegroundColor DarkGray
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

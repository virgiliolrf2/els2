` = Get-Content 'C:\Users\Virgilio\Desktop\projetos\elysium\dashboard\src\pages\Billing.tsx'
` = @('Wallet','Plus','Zap','Crown','CreditCard','ArrowUpRight','ArrowDownRight','Shield','CheckCircle','XCircle','AlertTriangle','Receipt','Settings','Trash2','Clock','Cpu','ArrowRight','Sparkles','X')
foreach (` in `) {
    ` = 0
    foreach (` in `) {
        if (` -notmatch '^\s*import' -and ` -notmatch '^\s*from' -and ` -match [regex]::Escape(`)) {
            `++
        }
    }
    Write-Host "` : `"
}

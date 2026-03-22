import { useSettingsStore } from '@/store/settings'

/* ── Translation shape ── */
interface TranslationStrings {
    settings: { title: string; tabs: { general: string; account: string; privacy: string; billing: string; usage: string; connectors: string; cloudAccounts: string; apiKeys: string } }
    general: {
        profile: string; profileDesc: string; fullName: string; nickname: string; nicknameHint: string
        jobRole: string; jobRoleDefault: string
        jobRoles: { developer: string; mlEngineer: string; researcher: string; student: string; manager: string; other: string }
        preferencesLabel: string; preferencesPlaceholder: string; preferencesHint: string
        notifications: string; notificationsDesc: string
        emailNotifs: string; emailNotifsDesc: string
        jobCompleteAlerts: string; jobCompleteAlertsDesc: string
        jobFailedAlerts: string; jobFailedAlertsDesc: string
        appearance: string; appearanceDesc: string; colorMode: string
        themeLight: string; themeDark: string; themeAuto: string
        chatFont: string; fontDefault: string; fontSans: string; fontSystem: string; fontDyslexia: string
        language: string; langPt: string; langEn: string
    }
    account: { title: string; desc: string; email: string; walletId: string; plan: string; freeTier: string; active: string }
    privacy: {
        title: string; desc: string
        dataRetention: string; dataRetentionDesc: string
        encryption: string; encryptionDesc: string
        dangerZone: string; dangerZoneDesc: string
        deleteAccount: string; deleteAccountDesc: string; deleteAccountBtn: string
        piiDetection: string; piiDetectionDesc: string
        complianceScore: string; complianceScoreDesc: string
        datasetsScanned: string; datasetsNotScanned: string
        retentionPolicies: string; deletionProofs: string
        privacyLevels: string; standard: string; high: string; maximum: string
        gdprReport: string; dsarReport: string; dpiaReport: string
        generateReport: string; downloadReport: string
        federatedLearning: string; federatedLearningDesc: string
        syntheticData: string; syntheticDataDesc: string
    }
    billing: {
        plan: string; gpuHoursIncluded: string; perMonth: string; subscriptionRenew: string
        payment: string; noPaymentMethod: string; extraUsage: string
        spendingLimit: string; noLimit: string; recentInvoices: string
        date: string; total: string; status: string; paid: string
        viewBilling: string; cancelPlan: string
    }
    usage: {
        title: string; desc: string; gpuHours: string; used: string; resetsAt: string
        resetsIn: string; currentPeriod: string
        extraUsage: string; extraUsageDesc: string
        currentSpend: string; limit: string; lastUpdated: string
        monthlySpendingLimit: string; currentBalance: string
        autoRechargeOff: string; autoRechargeOn: string
        noLimitSet: string; ofLimit: string
        hours: string; minutes: string
        resetDate: string; spent: string
        credits: string; creditsDesc: string; creditsDescFree: string
        addCredits: string; noCardYet: string
        creditsConsumed: string; creditsConsumedDesc: string; creditsSpent: string
        included: string; payPerUse: string
        gpuHoursExhausted: string
        history: string; historyEmpty: string
        historyCredit: string; historyDebit: string; historyRefund: string
        date: string; amount: string; description: string
        showMore: string
    }
    connectors: { title: string; desc: string; addHint: string; add: string }
    cloudAccounts: {
        title: string; desc: string; addTitle: string
        providerHF: string; providerS3: string; providerGCS: string
        labelField: string; tokenField: string
        accessKeyField: string; secretKeyField: string; regionField: string; bucketField: string
        serviceAccountField: string; projectIdField: string
        validateSave: string; validating: string; deleteConfirm: string
        statusActive: string; statusInvalid: string
        noAccounts: string
        connectHF: string; connectGoogle: string; orManual: string
    }
    apiKeys: {
        title: string; desc: string; noKeys: string
        activeKeys: (n: number) => string
        manageHint: string; manage: string
        createKey: string; keyName: string; keyNamePlaceholder: string
        create: string; creating: string; deleteKey: string
        deleteConfirm: string; deleteConfirmDesc: (name: string) => string
        createdAt: string; expires: string; never: string
        copyWarning: string; copied: string; copyKey: string
    }
    sidebar: { settings: string; upgrade: string; logout: string }
}

/* ── Portuguese (default) ── */
const pt: TranslationStrings = {
    // Settings Modal
    settings: {
        title: 'Configurações',
        tabs: {
            general: 'Geral',
            account: 'Conta',
            privacy: 'Privacidade',
            billing: 'Cobrança',
            usage: 'Uso',
            connectors: 'Conectores',
            cloudAccounts: 'Contas Cloud',
            apiKeys: 'API Keys',
        },
    },

    // General Tab
    general: {
        profile: 'Perfil',
        profileDesc: 'Informações sobre você para personalizar a experiência.',
        fullName: 'Nome completo',
        nickname: 'Como o Elysium deveria te chamar?',
        nicknameHint: 'Esse nome será usado nas saudações e interações',
        jobRole: 'O que melhor descreve seu trabalho?',
        jobRoleDefault: 'Selecione sua função',
        jobRoles: {
            developer: 'Desenvolvedor',
            mlEngineer: 'ML Engineer',
            researcher: 'Pesquisador',
            student: 'Estudante',
            manager: 'Gestor',
            other: 'Outro',
        },
        preferencesLabel: 'Quais preferências o Elysium deve considerar?',
        preferencesPlaceholder: 'ex. Eu programo principalmente em Python (não sou iniciante em programação)',
        preferencesHint: 'Suas preferências serão aplicadas a todas as interações.',

        // Notifications
        notifications: 'Notificações',
        notificationsDesc: 'Gerencie como você recebe atualizações.',
        emailNotifs: 'Notificações por email',
        emailNotifsDesc: 'Receba atualizações sobre sua conta e novidades.',
        jobCompleteAlerts: 'Alertas de job concluído',
        jobCompleteAlertsDesc: 'Seja notificado quando um treinamento terminar.',
        jobFailedAlerts: 'Alertas de job com falha',
        jobFailedAlertsDesc: 'Seja notificado quando um treinamento falhar.',

        // Appearance
        appearance: 'Aparência',
        appearanceDesc: 'Personalize a interface visual.',
        colorMode: 'Modo de cor',
        themeLight: 'Claro',
        themeDark: 'Escuro',
        themeAuto: 'Auto',
        chatFont: 'Fonte do chat',
        fontDefault: 'Padrão',
        fontSans: 'Sans',
        fontSystem: 'Sistema',
        fontDyslexia: 'Amigável para dislexia',
        language: 'Idioma',
        langPt: 'Português',
        langEn: 'English',
    },

    // Account Tab
    account: {
        title: 'Conta',
        desc: 'Informações da sua conta Elysium.',
        email: 'Email',
        walletId: 'Wallet ID',
        plan: 'Plano',
        freeTier: 'Free Tier',
        active: 'Ativo',
    },

    // Privacy Tab
    privacy: {
        title: 'Privacidade & Compliance',
        desc: 'Controle de privacidade de dados, detecção de PII e compliance regulatório.',
        dataRetention: 'Retenção de dados',
        dataRetentionDesc: 'Seus dados de treinamento são processados em ambientes isolados e não são compartilhados com terceiros. Modelos treinados e datasets ficam armazenados apenas na sua conta.',
        encryption: 'Criptografia E2E',
        encryptionDesc: 'Comunicações criptografadas em trânsito (TLS/mTLS) e dados sensíveis protegidos com X25519/ChaCha20. Workers recebem apenas tokens numéricos em modos high/maximum.',
        dangerZone: 'Zona de perigo',
        dangerZoneDesc: 'Ações irreversíveis na sua conta.',
        deleteAccount: 'Excluir conta',
        deleteAccountDesc: 'Ao excluir sua conta, todos os dados, modelos e histórico serão permanentemente removidos.',
        deleteAccountBtn: 'Excluir conta (em breve)',
        piiDetection: 'Detecção de PII',
        piiDetectionDesc: 'Detecção automática de informações pessoais identificáveis (email, CPF, telefone, cartão de crédito) em datasets enviados.',
        complianceScore: 'Score de Compliance',
        complianceScoreDesc: 'Pontuação baseada em práticas de privacidade ativas na sua conta.',
        datasetsScanned: 'Datasets escaneados',
        datasetsNotScanned: 'Datasets sem scan',
        retentionPolicies: 'Políticas de retenção',
        deletionProofs: 'Provas de deleção',
        privacyLevels: 'Níveis de privacidade utilizados',
        standard: 'Standard',
        high: 'High (E2E + DP)',
        maximum: 'Maximum (E2E + DP + TEE)',
        gdprReport: 'Relatório GDPR',
        dsarReport: 'Solicitação DSAR',
        dpiaReport: 'Avaliação DPIA',
        generateReport: 'Gerar relatório',
        downloadReport: 'Baixar relatório',
        federatedLearning: 'Aprendizado Federado',
        federatedLearningDesc: 'Treine modelos sem enviar dados brutos — apenas gradientes criptografados saem da sua rede.',
        syntheticData: 'Dados Sintéticos',
        syntheticDataDesc: 'Gere versões sintéticas dos seus datasets para treinar sem expor dados reais.',
    },

    // Billing Tab
    billing: {
        plan: 'Plano',
        gpuHoursIncluded: 'GPU hours incluídas',
        perMonth: '/mês',
        subscriptionRenew: 'Sua assinatura será renovada automaticamente em',
        payment: 'Pagamento',
        noPaymentMethod: 'Nenhum método de pagamento cadastrado.',
        extraUsage: 'Uso extra',
        spendingLimit: 'Limite de gastos',
        noLimit: 'Nenhum limite configurado',
        recentInvoices: 'Faturas recentes',
        date: 'Data',
        total: 'Total',
        status: 'Status',
        paid: 'Pago',
        viewBilling: 'Ver cobrança completa',
        cancelPlan: 'Cancelar plano',
    },

    // Usage Tab
    usage: {
        title: 'Uso',
        desc: 'Acompanhe o consumo de GPU e créditos do seu plano.',
        gpuHours: 'GPU Hours',
        used: 'usado',
        resetsAt: 'Reinicia em',
        resetsIn: 'Reinicia em',
        currentPeriod: 'Período atual',
        extraUsage: 'Uso extra',
        extraUsageDesc: 'Uso além das horas incluídas do plano.',
        currentSpend: 'Gasto atual',
        limit: 'Limite',
        lastUpdated: 'Última atualização',
        monthlySpendingLimit: 'Limite de gastos mensal',
        currentBalance: 'Saldo atual',
        autoRechargeOff: 'Recarregamento automático desativado',
        autoRechargeOn: 'Recarregamento automático ativado',
        noLimitSet: 'Nenhum limite configurado',
        ofLimit: 'do limite',
        hours: 'h',
        minutes: 'min',
        resetDate: 'Reinicia em',
        spent: 'gasto',
        credits: 'Créditos',
        creditsDesc: 'Após consumir as GPU hours do plano, créditos serão usados automaticamente.',
        creditsDescFree: 'Adicione créditos para treinar modelos de IA. Cada hora de GPU é descontada do seu saldo.',
        addCredits: 'Adicionar créditos',
        noCardYet: 'Adicione um cartão para comprar créditos e treinar.',
        creditsConsumed: 'Créditos consumidos',
        creditsConsumedDesc: 'Horas de GPU além do plano foram descontadas dos seus créditos.',
        creditsSpent: 'Créditos gastos',
        included: 'incluídas',
        payPerUse: 'Pague por uso',
        gpuHoursExhausted: 'GPU hours esgotadas — usando créditos',
        history: 'Extrato',
        historyEmpty: 'Nenhuma transação ainda.',
        historyCredit: 'Crédito',
        historyDebit: 'Débito',
        historyRefund: 'Reembolso',
        date: 'Data',
        amount: 'Valor',
        description: 'Descrição',
        showMore: 'Ver mais',
    },

    // Connectors Tab
    connectors: {
        title: 'Webhooks',
        desc: 'Receba notificações POST quando seus treinamentos terminarem ou falharem.',
        addHint: 'Receba notificações POST quando jobs concluírem ou falharem',
        add: 'Adicionar',
    },

    // Cloud Accounts Tab
    cloudAccounts: {
        title: 'Contas Cloud',
        desc: 'Conecte serviços de armazenamento em nuvem para importar datasets.',
        addTitle: 'Adicionar conta',
        providerHF: 'HuggingFace',
        providerS3: 'AWS S3',
        providerGCS: 'Google Cloud Storage',
        labelField: 'Nome da conta',
        tokenField: 'Token de acesso',
        accessKeyField: 'Access Key ID',
        secretKeyField: 'Secret Access Key',
        regionField: 'Região',
        bucketField: 'Bucket',
        serviceAccountField: 'JSON da Service Account',
        projectIdField: 'Project ID',
        validateSave: 'Validar e Salvar',
        validating: 'Validando...',
        deleteConfirm: 'Tem certeza que deseja remover esta conta?',
        statusActive: 'Conectado',
        statusInvalid: 'Inválido',
        noAccounts: 'Nenhuma conta conectada',
        connectHF: 'Conectar com HuggingFace',
        connectGoogle: 'Conectar com Google Cloud',
        orManual: 'ou adicionar manualmente',
    },

    // API Keys Tab
    apiKeys: {
        title: 'API Keys',
        desc: 'Gerencie suas chaves de acesso à API Elysium.',
        noKeys: 'Nenhuma chave criada',
        activeKeys: (n: number) => `${n} chave${n > 1 ? 's' : ''} ativa${n > 1 ? 's' : ''}`,
        manageHint: 'Crie e gerencie chaves para acessar a API programaticamente.',
        manage: 'Gerenciar API Keys',
        createKey: 'Criar nova chave',
        keyName: 'Nome da chave',
        keyNamePlaceholder: 'ex: meu-app-producao',
        create: 'Criar',
        creating: 'Criando...',
        deleteKey: 'Revogar chave',
        deleteConfirm: 'Revogar chave?',
        deleteConfirmDesc: (name: string) => `A chave "${name}" será revogada permanentemente. Aplicações usando esta chave perderão acesso.`,
        createdAt: 'Criada em',
        expires: 'Expira',
        never: 'Nunca',
        copyWarning: 'Copie esta chave agora. Ela não será exibida novamente.',
        copied: 'Copiado!',
        copyKey: 'Copiar chave',
    },
    sidebar: { settings: 'Configurações', upgrade: 'Fazer upgrade', logout: 'Sair' },
}

/* ── English ── */
const en: TranslationStrings = {
    settings: {
        title: 'Settings',
        tabs: {
            general: 'General',
            account: 'Account',
            privacy: 'Privacy',
            billing: 'Billing',
            usage: 'Usage',
            connectors: 'Connectors',
            cloudAccounts: 'Cloud Accounts',
            apiKeys: 'API Keys',
        },
    },

    general: {
        profile: 'Profile',
        profileDesc: 'Information about you to personalize the experience.',
        fullName: 'Full name',
        nickname: 'How should Elysium address you?',
        nicknameHint: 'This name will be used in greetings and interactions',
        jobRole: 'What best describes your role?',
        jobRoleDefault: 'Select your role',
        jobRoles: {
            developer: 'Developer',
            mlEngineer: 'ML Engineer',
            researcher: 'Researcher',
            student: 'Student',
            manager: 'Manager',
            other: 'Other',
        },
        preferencesLabel: 'What preferences should Elysium consider?',
        preferencesPlaceholder: 'e.g. I mainly code in Python (not a beginner at programming)',
        preferencesHint: 'Your preferences will be applied to all interactions.',

        notifications: 'Notifications',
        notificationsDesc: 'Manage how you receive updates.',
        emailNotifs: 'Email notifications',
        emailNotifsDesc: 'Receive updates about your account and news.',
        jobCompleteAlerts: 'Job completed alerts',
        jobCompleteAlertsDesc: 'Get notified when a training job finishes.',
        jobFailedAlerts: 'Job failed alerts',
        jobFailedAlertsDesc: 'Get notified when a training job fails.',

        appearance: 'Appearance',
        appearanceDesc: 'Customize the visual interface.',
        colorMode: 'Color mode',
        themeLight: 'Light',
        themeDark: 'Dark',
        themeAuto: 'Auto',
        chatFont: 'Chat font',
        fontDefault: 'Default',
        fontSans: 'Sans',
        fontSystem: 'System',
        fontDyslexia: 'Dyslexia-friendly',
        language: 'Language',
        langPt: 'Português',
        langEn: 'English',
    },

    account: {
        title: 'Account',
        desc: 'Your Elysium account information.',
        email: 'Email',
        walletId: 'Wallet ID',
        plan: 'Plan',
        freeTier: 'Free Tier',
        active: 'Active',
    },

    privacy: {
        title: 'Privacy & Compliance',
        desc: 'Data privacy controls, PII detection, and regulatory compliance.',
        dataRetention: 'Data retention',
        dataRetentionDesc: 'Your training data is processed in isolated environments and is not shared with third parties. Trained models and datasets are stored only in your account.',
        encryption: 'E2E Encryption',
        encryptionDesc: 'Communications encrypted in transit (TLS/mTLS) and sensitive data protected with X25519/ChaCha20. Workers receive only numeric tokens in high/maximum modes.',
        dangerZone: 'Danger zone',
        dangerZoneDesc: 'Irreversible actions on your account.',
        deleteAccount: 'Delete account',
        deleteAccountDesc: 'Deleting your account will permanently remove all data, models, and history.',
        deleteAccountBtn: 'Delete account (coming soon)',
        piiDetection: 'PII Detection',
        piiDetectionDesc: 'Automatic detection of personally identifiable information (email, SSN, phone, credit card) in uploaded datasets.',
        complianceScore: 'Compliance Score',
        complianceScoreDesc: 'Score based on active privacy practices in your account.',
        datasetsScanned: 'Datasets scanned',
        datasetsNotScanned: 'Datasets not scanned',
        retentionPolicies: 'Retention policies',
        deletionProofs: 'Deletion proofs',
        privacyLevels: 'Privacy levels used',
        standard: 'Standard',
        high: 'High (E2E + DP)',
        maximum: 'Maximum (E2E + DP + TEE)',
        gdprReport: 'GDPR Report',
        dsarReport: 'DSAR Request',
        dpiaReport: 'DPIA Assessment',
        generateReport: 'Generate report',
        downloadReport: 'Download report',
        federatedLearning: 'Federated Learning',
        federatedLearningDesc: 'Train models without sending raw data — only encrypted gradients leave your network.',
        syntheticData: 'Synthetic Data',
        syntheticDataDesc: 'Generate synthetic versions of your datasets to train without exposing real data.',
    },

    billing: {
        plan: 'Plan',
        gpuHoursIncluded: 'GPU hours included',
        perMonth: '/month',
        subscriptionRenew: 'Your subscription will automatically renew on',
        payment: 'Payment',
        noPaymentMethod: 'No payment method on file.',
        extraUsage: 'Extra usage',
        spendingLimit: 'Spending limit',
        noLimit: 'No limit configured',
        recentInvoices: 'Recent invoices',
        date: 'Date',
        total: 'Total',
        status: 'Status',
        paid: 'Paid',
        viewBilling: 'View full billing',
        cancelPlan: 'Cancel plan',
    },

    usage: {
        title: 'Usage',
        desc: 'Track your GPU consumption and credits.',
        gpuHours: 'GPU Hours',
        used: 'used',
        resetsAt: 'Resets at',
        resetsIn: 'Resets in',
        currentPeriod: 'Current period',
        extraUsage: 'Extra usage',
        extraUsageDesc: 'Usage beyond your plan\'s included hours.',
        currentSpend: 'Current spend',
        limit: 'Limit',
        lastUpdated: 'Last updated',
        monthlySpendingLimit: 'Monthly spending limit',
        currentBalance: 'Current balance',
        autoRechargeOff: 'Auto-recharge disabled',
        autoRechargeOn: 'Auto-recharge enabled',
        noLimitSet: 'No limit set',
        ofLimit: 'of limit',
        hours: 'h',
        minutes: 'min',
        resetDate: 'Resets on',
        spent: 'spent',
        credits: 'Credits',
        creditsDesc: 'After your plan\'s GPU hours run out, credits are used automatically.',
        creditsDescFree: 'Add credits to train AI models. Each GPU hour is deducted from your balance.',
        addCredits: 'Add credits',
        noCardYet: 'Add a card to purchase credits and start training.',
        creditsConsumed: 'Credits consumed',
        creditsConsumedDesc: 'GPU hours beyond your plan were deducted from your credits.',
        creditsSpent: 'Credits spent',
        included: 'included',
        payPerUse: 'Pay per use',
        gpuHoursExhausted: 'GPU hours exhausted — using credits',
        history: 'Transaction history',
        historyEmpty: 'No transactions yet.',
        historyCredit: 'Credit',
        historyDebit: 'Debit',
        historyRefund: 'Refund',
        date: 'Date',
        amount: 'Amount',
        description: 'Description',
        showMore: 'Show more',
    },

    connectors: {
        title: 'Webhooks',
        desc: 'Receive POST notifications when your training jobs complete or fail.',
        addHint: 'Receive POST notifications when jobs complete or fail',
        add: 'Add',
    },

    cloudAccounts: {
        title: 'Cloud Accounts',
        desc: 'Connect cloud storage services to import datasets.',
        addTitle: 'Add account',
        providerHF: 'HuggingFace',
        providerS3: 'AWS S3',
        providerGCS: 'Google Cloud Storage',
        labelField: 'Account name',
        tokenField: 'Access token',
        accessKeyField: 'Access Key ID',
        secretKeyField: 'Secret Access Key',
        regionField: 'Region',
        bucketField: 'Bucket',
        serviceAccountField: 'Service Account JSON',
        projectIdField: 'Project ID',
        validateSave: 'Validate & Save',
        validating: 'Validating...',
        deleteConfirm: 'Are you sure you want to remove this account?',
        statusActive: 'Connected',
        statusInvalid: 'Invalid',
        noAccounts: 'No accounts connected',
        connectHF: 'Connect with HuggingFace',
        connectGoogle: 'Connect with Google Cloud',
        orManual: 'or add manually',
    },

    apiKeys: {
        title: 'API Keys',
        desc: 'Manage your Elysium API access keys.',
        noKeys: 'No keys created',
        activeKeys: (n: number) => `${n} active key${n > 1 ? 's' : ''}`,
        manageHint: 'Create and manage keys to access the API programmatically.',
        manage: 'Manage API Keys',
        createKey: 'Create new key',
        keyName: 'Key name',
        keyNamePlaceholder: 'e.g. my-app-production',
        create: 'Create',
        creating: 'Creating...',
        deleteKey: 'Revoke key',
        deleteConfirm: 'Revoke key?',
        deleteConfirmDesc: (name: string) => `The key "${name}" will be permanently revoked. Applications using this key will lose access.`,
        createdAt: 'Created',
        expires: 'Expires',
        never: 'Never',
        copyWarning: 'Copy this key now. It will not be shown again.',
        copied: 'Copied!',
        copyKey: 'Copy key',
    },
    sidebar: { settings: 'Settings', upgrade: 'Upgrade plan', logout: 'Log out' },
}

/* ── Translations map ── */
const translations: Record<string, TranslationStrings> = { pt, en }

export type Language = 'pt' | 'en'
export type Translations = TranslationStrings

/**
 * Hook that returns the full translations object for the current language.
 * Usage: const t = useTranslation()
 *        <h1>{t.settings.title}</h1>
 */
export function useTranslation(): TranslationStrings {
    const language = useSettingsStore((s) => s.language)
    return translations[language] ?? translations.pt
}

/**
 * Non-hook version for outside React (rare cases).
 */
export function getTranslation(lang: Language): TranslationStrings {
    return translations[lang] ?? translations.pt
}

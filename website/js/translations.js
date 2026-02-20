
const translations = {
    "en": {
        "nav_dashboard": "Dashboard",
        "nav_upload": "Upload Dataset",
        "nav_train": "New Training",
        "nav_billing": "Billing",
        "hero_title_1": "Train Custom AI Models",
        "hero_title_2": "In Minutes, Not Months",
        "hero_subtitle": "No ML expertise required. Upload your data, pick a template, and get a production-ready AI model.",
        "hero_subtitle_bold": "up to 60% cheaper",
        "hero_subtitle_end": " than AWS SageMaker.",
        "hero_cta": "Start Training Free",
        "hero_see_how": "See How It Works",
        "hero_note": "No credit card required",
        "nodes_online": "nodes online",
        "stat_nodes_online": "Nodes Online",
        "stat_jobs_completed": "Jobs Completed",
        "stat_active_workers": "Active Workers",
        "features_badge": "FEATURES",
        "features_title": "Why Companies Choose Elysium",
        "features_subtitle": "Everything you need to train production AI models",
        "btn_start": "Start Training",
        "btn_login": "Login",
        "stats_jobs": "Total Jobs",
        "stats_active": "Active",
        "stats_datasets": "Datasets",
        "stats_credits": "Credits",
        "table_job_id": "Job ID",
        "table_model": "Model",
        "table_dataset": "Dataset",
        "table_status": "Status",
        "table_progress": "Progress",
        "table_actions": "Actions",
        "bill_add_credits": "Add Compute Credits",
        "bill_pay_stripe": "Pay with Stripe",
        "bill_current_balance": "Current Balance",
        "bill_current_plan": "Current Plan"
    },
    "pt": {
        "nav_dashboard": "Painel",
        "nav_upload": "Enviar Dataset",
        "nav_train": "Novo Treino",
        "nav_billing": "Faturamento",
        "hero_title_1": "Treine Modelos de IA",
        "hero_title_2": "Em Minutos, Não Meses",
        "hero_subtitle": "Sem necessidade de especialistas. Envie seus dados, escolha um modelo e treine para produção.",
        "hero_subtitle_bold": "80% mais barato",
        "hero_subtitle_end": " que AWS SageMaker.",
        "hero_cta": "Começar Grátis",
        "hero_see_how": "Como Funciona",
        "hero_note": "Sem cartão de crédito",
        "nodes_online": "nós online",
        "stat_nodes_online": "Nós Online",
        "stat_jobs_completed": "Jobs Concluídos",
        "stat_active_workers": "Workers Ativos",
        "features_badge": "RECURSOS",
        "features_title": "Por que escolher Elysium",
        "features_subtitle": "Tudo que você precisa para treinar modelos de IA em produção",
        "btn_start": "Começar Treino",
        "btn_login": "Entrar",
        "stats_jobs": "Total de Jobs",
        "stats_active": "Ativos",
        "stats_datasets": "Datasets",
        "stats_credits": "Créditos",
        "table_job_id": "ID do Job",
        "table_model": "Modelo",
        "table_dataset": "Dataset",
        "table_status": "Status",
        "table_progress": "Progresso",
        "table_actions": "Ações",
        "bill_add_credits": "Adicionar Créditos",
        "bill_pay_stripe": "Pagar com Stripe",
        "bill_current_balance": "Saldo Atual",
        "bill_current_plan": "Plano Atual"
    }
};

function translatePage() {
    const lang = navigator.language.startsWith('pt') ? 'pt' : 'en';
    const dict = translations[lang];

    document.querySelectorAll('[data-i18n]').forEach(el => {
        const key = el.getAttribute('data-i18n');
        if (dict[key]) {
            if (el.tagName === 'INPUT' && el.getAttribute('placeholder')) {
                el.placeholder = dict[key];
            } else {
                el.innerText = dict[key];
            }
        }
    });
}

document.addEventListener('DOMContentLoaded', translatePage);

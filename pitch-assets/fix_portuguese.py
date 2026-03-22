#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Fix ALL Portuguese accent/spelling errors across all 16 slides.
Also fix SDK code on slide 13 (conceptual error).
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pptx import Presentation

INPUT = 'Elysium_NeuralMind_Proposta_v6.pptx'
OUTPUT = 'Elysium_NeuralMind_Proposta_v7.pptx'

prs = Presentation(INPUT)

# ── Global find-replace map ──
# Each (old, new) pair — applied to ALL runs in ALL slides
REPLACEMENTS = [
    # ─── Slide 1 ───
    ('Proposta Tecnica para', 'Proposta Técnica para'),

    # ─── Slide 2 ───
    ('POR QUE VOCES', 'POR QUE VOCÊS'),
    ('Portugues brasileiro. Referencia', 'Português brasileiro. Referência'),
    ('juridico com', 'jurídico com'),
    ('aprovacao)', 'aprovação)'),
    ('semantica corporativa', 'semântica corporativa'),
    ('escritorios, seguros', 'escritórios, seguros'),
    ('Voces treinam', 'Vocês treinam'),
    ('juridicos sao sensiveis', 'jurídicos são sensíveis'),
    ('seguranca sao requisitos, nao opcionais', 'segurança são requisitos, não opcionais'),
    ('em portugues exige', 'em português exige'),
    ('unico cloud', 'único cloud'),
    ('caro e escasso', 'caro e escasso'),  # correct already, but keep for safety

    # ─── Slide 3 ───
    ('Fundada por Virgilio Filho  |  Vitoria (ES)',
     'Fundada por Virgílio Filho  |  Vitória (ES)'),

    # ─── Slide 4 ───
    ('cortes de preco em', 'cortes de preço em'),

    # ─── Slide 7 (RESILIENCIA) ───
    ('RESILIENCIA', 'RESILIÊNCIA'),
    ('alguem desligar', 'alguém desligar'),
    ('Deteccao', 'Detecção'),
    ('nao responde: alerta', 'não responde: alerta'),
    ('Backup worker e promovido', 'Backup worker é promovido'),
    ('se disponivel', 'se disponível'),
    ('Recuperacao', 'Recuperação'),
    ('sem interrupcao', 'sem interrupção'),
    ('Comparacao: o que acontece quando um no cai?',
     'Comparação: o que acontece quando um nó cai?'),
    ('failover automatico', 'failover automático'),
    ('nao salvou checkpoint', 'não salvou checkpoint'),

    # ─── Slide 9 (ECONOMIA) ───
    ('de reducao estimada', 'de redução estimada'),

    # ─── Slide 11 (NA PRÁTICA) ───
    ('ja existe. Imagina', 'já existe. Imagine'),
    ('fracao do que', 'fração do que'),
    ('CPT para dominio', 'CPT para domínio'),
    ('para regulatorio, compliance e auditoria publica',
     'para regulatório, compliance e auditoria pública'),
    ('regulatorio / compliance', 'regulatório / compliance'),

    # ─── Slide 13 (INTEGRAÇÃO — SDK fix) ───
    ('# Escalar o Jurema para 13B', '# Fine-tune do Jurema para regulatório'),
    ('job.download("./jurema-13b-regulatory")', 'job.download("./jurema-7b-regulatory")'),

    # ─── Slide 14 (STATUS) ───
    ('Aqui esta a prova', 'Aqui está a prova'),
    ('de servicos (scheduler', 'de serviços (scheduler'),
    ('de otimizacao anti-latencia', 'de otimização anti-latência'),
    ('Stack tecnico completo', 'Stack técnico completo'),

    # ─── Slide 15 (VAMOS CONVERSAR) ───
    ('CPT regulatorio,', 'CPT regulatório.'),

    # ─── Slide 16 ───
    ('Vitoria (ES)  |  Brasil', 'Vitória (ES)  |  Brasil'),
]

# ── Apply replacements ──
fix_count = 0

for slide_idx, slide in enumerate(prs.slides):
    for shape in slide.shapes:
        # Text frames
        if shape.has_text_frame:
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    original = run.text
                    modified = original
                    for old, new in REPLACEMENTS:
                        if old in modified:
                            modified = modified.replace(old, new)
                    if modified != original:
                        run.text = modified
                        fix_count += 1
                        print(f'  Slide {slide_idx+1}, shape {shape.shape_id}: '
                              f'"{original[:60]}" → "{modified[:60]}"')

        # Tables
        if shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    if cell.text_frame:
                        for para in cell.text_frame.paragraphs:
                            for run in para.runs:
                                original = run.text
                                modified = original
                                for old, new in REPLACEMENTS:
                                    if old in modified:
                                        modified = modified.replace(old, new)
                                if modified != original:
                                    run.text = modified
                                    fix_count += 1
                                    print(f'  Slide {slide_idx+1} [table]: '
                                          f'"{original[:60]}" → "{modified[:60]}"')

print(f'\nTotal fixes applied: {fix_count}')
prs.save(OUTPUT)
print(f'Saved to {OUTPUT}')

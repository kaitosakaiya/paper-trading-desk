p='/workspace/paper-trading/analysis/patch_improve2.py'
L=open(p,encoding='utf-8').read().split('\n')
i=[k for k,l in enumerate(L) if l.startswith("rep('    # ---- improvements")][0]
L[i]="rep('    # ---- improvements' + chr(10) + '    P(\"' + chr(92) + 'n【改善できる点】\")', new_sections + '    # ---- improvements' + chr(10) + '    P(\"' + chr(92) + 'n【改善できる点】\")')"
open(p,'w',encoding='utf-8').write('\n'.join(L))

@echo off
REM Ativar o ambiente virtual
call .venv\Scripts\activate.bat

REM Executar o programa Python com os argumentos
python concilia_pdfs\__main__.py --btg inputs\btg.pdf --organize_dir inputs\organize_pdfs --out outputs --debug

REM Pausar para ver a saída (opcional, remova se não quiser)
pause
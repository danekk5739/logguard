"""Собирает выгрузку конфигурации 1С (XML, формат 2.20 платформы 8.3) из описаний ниже и модулей в 1c/src.

Конфигурация «Контроль журналов оборудования»:
  Справочник.Оборудование           - оборудование предприятия (учёт ведётся в 1С)
  Справочник.Сотрудники             - сотрудники с допуском к журналам: код - логин, роль, допуск действует
  РегистрСведений.ПроверкиЖурналов  - итоги проверок целостности (измерения Оборудование, Дата)
  Константа.КаталогОбмена           - папка exchange проекта
  ОбщийМодуль.ОбменСЖурналами       - выгрузка справочников и загрузка итогов проверки (CSV)
  ОбщиеКоманды ВыгрузитьСправочники, ЗагрузитьРезультатыПроверки и подсистема «Контроль журналов»

Идентификаторы объектов вычисляются из имён (uuid5), поэтому выгрузка при каждой сборке одинаковая.
Запуск: python3 1c/make_config.py <папка выгрузки>   (вызывается из 1c/build.sh)
"""
import shutil
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
NAMESPACE = uuid.UUID("5d2e7a10-17c4-4b8a-9e31-1c0de0017a17")
NS = ('xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:app="http://v8.1c.ru/8.2/managed-application/core" '
      'xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config" '
      'xmlns:cmi="http://v8.1c.ru/8.2/managed-application/cmi" xmlns:ent="http://v8.1c.ru/8.1/data/enterprise" '
      'xmlns:lf="http://v8.1c.ru/8.2/managed-application/logform" xmlns:style="http://v8.1c.ru/8.1/data/ui/style" '
      'xmlns:sys="http://v8.1c.ru/8.1/data/ui/fonts/system" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
      'xmlns:v8ui="http://v8.1c.ru/8.1/data/ui" xmlns:web="http://v8.1c.ru/8.1/data/ui/colors/web" '
      'xmlns:win="http://v8.1c.ru/8.1/data/ui/colors/windows" xmlns:xen="http://v8.1c.ru/8.3/xcf/enums" '
      'xmlns:xpr="http://v8.1c.ru/8.3/xcf/predef" xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
      'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
      'version="2.20"')


def uid(*parts):
    return str(uuid.uuid5(NAMESPACE, "/".join(parts)))


def syn(text):
    return f"<v8:item><v8:lang>ru</v8:lang><v8:content>{text}</v8:content></v8:item>"


def number(digits, fraction):
    return (f"<v8:Type>xs:decimal</v8:Type><v8:NumberQualifiers><v8:Digits>{digits}</v8:Digits>"
            f"<v8:FractionDigits>{fraction}</v8:FractionDigits><v8:AllowedSign>Nonnegative</v8:AllowedSign>"
            "</v8:NumberQualifiers>")


def string(length):
    return (f"<v8:Type>xs:string</v8:Type><v8:StringQualifiers><v8:Length>{length}</v8:Length>"
            "<v8:AllowedLength>Variable</v8:AllowedLength></v8:StringQualifiers>")


BOOLEAN = "<v8:Type>xs:boolean</v8:Type>"
DATE = ("<v8:Type>xs:dateTime</v8:Type><v8:DateQualifiers><v8:DateFractions>Date</v8:DateFractions>"
        "</v8:DateQualifiers>")
DEVICE_REF = "<v8:Type>cfg:CatalogRef.Оборудование</v8:Type>"


def generated(owner, kinds):
    return "".join(
        f'<xr:GeneratedType name="{kind}.{owner}" category="{category}">'
        f"<xr:TypeId>{uid(owner, kind, 'type')}</xr:TypeId><xr:ValueId>{uid(owner, kind, 'value')}</xr:ValueId>"
        "</xr:GeneratedType>" for kind, category in kinds)


def field(tag, owner, name, title, typ, extra=""):
    return (f'<{tag} uuid="{uid(owner, name)}"><Properties><Name>{name}</Name><Synonym>{syn(title)}</Synonym>'
            f"<Comment/><Type>{typ}</Type>{extra}</Properties></{tag}>")


def write(out, rel, body):
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('﻿<?xml version="1.0" encoding="UTF-8"?>\n' + f"<MetaDataObject {NS}>{body}</MetaDataObject>",
                    encoding="utf-8")


def module(out, rel, src_name):
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("﻿" + (SRC / src_name).read_text(encoding="utf-8"), encoding="utf-8")


CATALOG_KINDS = [("CatalogObject", "Object"), ("CatalogRef", "Ref"), ("CatalogSelection", "Selection"),
                 ("CatalogList", "List"), ("CatalogManager", "Manager")]


def catalog(out, name, title, item, code_length, fields):
    write(out, f"Catalogs/{name}.xml", f"""<Catalog uuid="{uid(name)}">
<InternalInfo>{generated(name, CATALOG_KINDS)}</InternalInfo>
<Properties><Name>{name}</Name><Synonym>{syn(title)}</Synonym><Comment/>
<Hierarchical>false</Hierarchical><CodeLength>{code_length}</CodeLength><DescriptionLength>100</DescriptionLength>
<CodeType>String</CodeType><CodeAllowedLength>Variable</CodeAllowedLength><CheckUnique>true</CheckUnique>
<Autonumbering>false</Autonumbering><DefaultPresentation>AsDescription</DefaultPresentation>
<ObjectPresentation>{syn(item)}</ObjectPresentation></Properties>
<ChildObjects>{"".join(field("Attribute", name, *f) for f in fields)}</ChildObjects></Catalog>""")


def catalogs(out):
    catalog(out, "Оборудование", "Оборудование", "Устройство", 20, [
        ("Тип", "Тип оборудования", string(40)),
        ("Участок", "Участок", string(60)),
        ("ИнвентарныйНомер", "Инвентарный номер", string(20)),
    ])
    catalog(out, "Сотрудники", "Сотрудники с допуском к журналам", "Сотрудник", 32, [
        ("Роль", "Роль (оператор, инженер, аудитор)", string(20)),
        ("Активен", "Допуск действует", BOOLEAN),
    ])


def register(out):
    dims = "".join([
        field("Dimension", "ПроверкиЖурналов", "Оборудование", "Оборудование", DEVICE_REF),
        field("Dimension", "ПроверкиЖурналов", "Дата", "Дата", DATE),
    ])
    res = "".join([
        field("Resource", "ПроверкиЖурналов", "Проверка", "Номер проверки", number(10, 0)),
        field("Resource", "ПроверкиЖурналов", "Записей", "Записей в журнале", number(10, 0)),
        field("Resource", "ПроверкиЖурналов", "Нарушений", "Нарушений", number(10, 0)),
        field("Resource", "ПроверкиЖурналов", "ПоследняяЗапись", "Последняя запись", string(10)),
        field("Resource", "ПроверкиЖурналов", "Отпечаток", "Отпечаток последней записи", string(16)),
        field("Resource", "ПроверкиЖурналов", "Итог", "Итог", string(30)),
    ])
    kinds = [("InformationRegisterRecord", "Record"), ("InformationRegisterManager", "Manager"),
             ("InformationRegisterSelection", "Selection"), ("InformationRegisterList", "List"),
             ("InformationRegisterRecordSet", "RecordSet"), ("InformationRegisterRecordKey", "RecordKey"),
             ("InformationRegisterRecordManager", "RecordManager")]
    write(out, "InformationRegisters/ПроверкиЖурналов.xml", f"""<InformationRegister uuid="{uid('ПроверкиЖурналов')}">
<InternalInfo>{generated('ПроверкиЖурналов', kinds)}</InternalInfo>
<Properties><Name>ПроверкиЖурналов</Name><Synonym>{syn('Проверки целостности журналов')}</Synonym><Comment/>
<InformationRegisterPeriodicity>Nonperiodical</InformationRegisterPeriodicity>
<WriteMode>Independent</WriteMode></Properties>
<ChildObjects>{res}{dims}</ChildObjects></InformationRegister>""")


def constant(out):
    kinds = [("ConstantManager", "Manager"), ("ConstantValueManager", "ValueManager"),
             ("ConstantValueKey", "ValueKey")]
    write(out, "Constants/КаталогОбмена.xml", f"""<Constant uuid="{uid('КаталогОбмена')}">
<InternalInfo>{generated('КаталогОбмена', kinds)}</InternalInfo>
<Properties><Name>КаталогОбмена</Name><Synonym>{syn('Каталог обмена')}</Synonym><Comment/>
<Type>{string(500)}</Type></Properties></Constant>""")


def common_module(out):
    write(out, "CommonModules/ОбменСЖурналами.xml", f"""<CommonModule uuid="{uid('ОбменСЖурналами')}"><Properties>
<Name>ОбменСЖурналами</Name><Synonym>{syn('Обмен с системой контроля журналов')}</Synonym><Comment/>
<Global>false</Global><ClientManagedApplication>false</ClientManagedApplication><Server>true</Server>
<ExternalConnection>false</ExternalConnection><ClientOrdinaryApplication>false</ClientOrdinaryApplication>
<ServerCall>true</ServerCall><Privileged>false</Privileged><ReturnValuesReuse>DontUse</ReturnValuesReuse>
</Properties></CommonModule>""")
    module(out, "CommonModules/ОбменСЖурналами/Ext/Module.bsl", "ОбменСЖурналами.bsl")


def command(out, name, title, tip, src):
    write(out, f"CommonCommands/{name}.xml", f"""<CommonCommand uuid="{uid(name)}"><Properties>
<Name>{name}</Name><Synonym>{syn(title)}</Synonym><Comment/>
<Group>ActionsPanelTools</Group><Representation>Auto</Representation><ToolTip>{syn(tip)}</ToolTip>
<IncludeHelpInContents>false</IncludeHelpInContents><CommandParameterType/>
<ParameterUseMode>Single</ParameterUseMode><ModifiesData>true</ModifiesData>
<OnMainServerUnavalableBehavior>Auto</OnMainServerUnavalableBehavior></Properties></CommonCommand>""")
    module(out, f"CommonCommands/{name}/Ext/CommandModule.bsl", src)


def subsystem(out):
    content = "".join(f"<xr:Item>{x}</xr:Item>" for x in (
        "Catalog.Оборудование", "Catalog.Сотрудники", "InformationRegister.ПроверкиЖурналов",
        "CommonCommand.ВыгрузитьСправочники", "CommonCommand.ЗагрузитьРезультатыПроверки"))
    write(out, "Subsystems/КонтрольЖурналов.xml", f"""<Subsystem uuid="{uid('КонтрольЖурналов')}"><Properties>
<Name>КонтрольЖурналов</Name><Synonym>{syn('Контроль журналов')}</Synonym><Comment/>
<IncludeHelpInContents>true</IncludeHelpInContents><IncludeInCommandInterface>true</IncludeInCommandInterface>
<UseOneCommand>false</UseOneCommand><Explanation/><Picture/><Content>{content}</Content></Properties>
<ChildObjects/></Subsystem>""")


def configuration(out, base):
    text = (base / "Configuration.xml").read_text(encoding="utf-8-sig")
    text = text.replace("<Name>Конфигурация</Name>", "<Name>КонтрольЖурналовОборудования</Name>")
    text = text.replace("<Synonym/>", f"<Synonym>{syn('Контроль журналов оборудования (учебная)')}</Synonym>", 1)
    children = ("<Language>Русский</Language><Subsystem>КонтрольЖурналов</Subsystem>"
                "<CommonModule>ОбменСЖурналами</CommonModule>"
                "<CommonCommand>ВыгрузитьСправочники</CommonCommand>"
                "<CommonCommand>ЗагрузитьРезультатыПроверки</CommonCommand>"
                "<Constant>КаталогОбмена</Constant><Catalog>Оборудование</Catalog><Catalog>Сотрудники</Catalog>"
                "<InformationRegister>ПроверкиЖурналов</InformationRegister>")
    text = text.replace("<Language>Русский</Language>", children)
    (out / "Configuration.xml").write_text("﻿" + text, encoding="utf-8")
    module(out, "Ext/ManagedApplicationModule.bsl", "МодульУправляемогоПриложения.bsl")


def main(out, base):
    out, base = Path(out), Path(base)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(base / "Languages", out / "Languages")
    shutil.copy(base / "ConfigDumpInfo.xml", out / "ConfigDumpInfo.xml")
    catalogs(out)
    register(out)
    constant(out)
    common_module(out)
    command(out, "ВыгрузитьСправочники", "Выгрузить оборудование и сотрудников",
            "Записать spravochnik_oborudovaniya.csv и sotrudniki.csv в каталог обмена",
            "КомандаВыгрузитьСправочники.bsl")
    command(out, "ЗагрузитьРезультатыПроверки", "Загрузить результаты проверки журналов",
            "Прочитать rezultaty_proverki.csv в регистр «Проверки целостности журналов»",
            "КомандаЗагрузитьРезультатыПроверки.bsl")
    subsystem(out)
    configuration(out, base)
    print("выгрузка конфигурации:", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

#! python3  # noqa: E265

"""
/***************************************************************************
 ExportGmlasPanel
                                 A QGIS plugin
 GMLAS Plugin
                             -------------------
        begin                : 2016-12-08
        git sha              : $Format:%H$
        copyright            : (C) 2016 by Arnaud Morvan - www.camptocamp.com
        email                : arnaud.morvan@camptocamp.com
 ***************************************************************************/

/***************************************************************************
 *                                                                         *
 *   This program is free software; you can redistribute it and/or modify  *
 *   it under the terms of the GNU General Public License as published by  *
 *   the Free Software Foundation; either version 2 of the License, or     *
 *   (at your option) any later version.                                   *
 *                                                                         *
 ***************************************************************************/
"""

import os
from pathlib import Path

from qgis.core import (
    QgsMessageLog,
    QgsProviderRegistry,
    QgsCoordinateReferenceSystem)
from osgeo import gdal
from qgis.core import QgsVectorLayer
from qgis.PyQt import uic
from qgis.PyQt.QtCore import pyqtSlot
from qgis.PyQt.QtWidgets import QDialog, QFileDialog
from qgis.utils import iface

from gml_application_schema_toolbox.gui import InputError
from gml_application_schema_toolbox.gui.gmlas_panel_mixin import GmlasPanelMixin
from gml_application_schema_toolbox.toolbelt import PlgLogger, PlgOptionsManager
from qgis.core import QgsVectorLayer, QgsDataSourceUri
import subprocess
from lxml import etree
import re



WIDGET, BASE = uic.loadUiType(
    os.path.join(os.path.dirname(__file__), "..", "ui", "export_gmlas_panel.ui")
)


gdal.UseExceptions()


class ExportGmlasPanel(BASE, WIDGET, GmlasPanelMixin):
    def __init__(self, parent=None):
        super(ExportGmlasPanel, self).__init__(parent)
        self.log = PlgLogger().log
        # map to the plugin log handler
        self.plg_logger = PlgLogger()
        self.setupUi(self)
        self.plg_settings = PlgOptionsManager().get_plg_settings()

        self.gmlasConfigLineEdit.setText(self.plg_settings.impex_gmlas_config)

    def showEvent(self, event):
        # Cannot do that in the constructor. The project is not fully setup when
        # it is called
        if not self.srsSelectionWidget.crs().isValid():
            self.srsSelectionWidget.setCrs(
                iface.mapCanvas().mapSettings().destinationCrs()
            )
        BASE.showEvent(self, event)

    # @pyqtSlot()
    # def on_gmlPathButton_clicked(self):
    #     filepath, suffix_filter = QFileDialog.getSaveFileName(
    #         parent=self,
    #         caption=self.tr("Save GML file"),
    #         directory="",
    #         filter=self.tr("GML files (*.gml *.xml)"),
    #     )
    #     if filepath:
    #         filepath = Path(filepath)
    #         filepath = filepath.with_suffix(".gml")
    #         self.gmlPathLineEdit.setText(str(filepath))

    @pyqtSlot()
    def on_gmlPathButton_clicked(self):
        folder = QFileDialog.getExistingDirectory(
            parent=self,
            caption=self.tr("Wybierz folder do zapisu plików XML"),
            directory="",
        )
        if folder:
            self.gmlPathLineEdit.setText(folder)

    @pyqtSlot()
    def on_xsdPathButton_clicked(self):
        cur_dir = os.path.dirname(self.gmlasConfigLineEdit.text())

        filepath, suffix_filter = QFileDialog.getOpenFileName(
            parent=self,
            caption=self.tr("Open XML schema definition file"),
            directory=cur_dir,
            filter=self.tr("XSD Files (*.xsd)"),
        )

        if filepath:
            self.xsdPathLineEdit.setText(filepath)

    def dst_datasource_name(self):
        gml_path = self.gmlPathLineEdit.text()
        if gml_path == "":
            raise InputError("You must select a GML output file")
        return gml_path

    def dataset_creation_options(self):
        config_file = self.gmlasConfigLineEdit.text()
        if config_file == "":
            raise InputError("You must select a GMLAS config file")

        options = {"CONFIG_FILE": config_file}

        xsd_path = self.xsdPathLineEdit.text()
        if xsd_path != "":
            options["INPUT_XSD"] = xsd_path

        return options

    def set_params_orgyginal(self):
        provider = self.databaseWidget.get_db_format
        uri = self.databaseWidget.get_database_connection
        src_layer = QgsVectorLayer(uri.uri(), "source", provider)

        options = []
        options.append('-f "GMLAS"')
        if provider == "postgres":
            options.append(f"-oo SCHEMAS={self.databaseWidget.selected_schema}")
        options.append("-oo LIST_ALL_TABLES=YES")
        # Reproject
        options.append(f"-t_srs {self.srsSelectionWidget.crs().authid()}")
        dataset_creation_options = self.dataset_creation_options()
        options.append(f"-dsco CONFIG_FILE={dataset_creation_options['CONFIG_FILE']}")
        if "INPUT_XSD" in dataset_creation_options:
            options.append(f"-dsco INPUT_XSD={dataset_creation_options['INPUT_XSD']}")
        # if self.plg_settings.debug_mode:
        #     options.append("--debug ON")

        gml_path = self.dst_datasource_name()
        params = {
            "INPUT": src_layer,
            "CONVERT_ALL_LAYERS": True,
            "OPTIONS": " ".join(options),
            "OUTPUT": gml_path,
        }
        return params

    def set_params(self):
        provider = self.databaseWidget.get_db_format
        if provider not in ("postgres", "postgresql"):
            raise InputError("Eksport per-tabela jest obsługiwany tylko dla PostgreSQL")

        uri = self.databaseWidget.get_database_connection
        if uri is None:
            raise InputError("Brak połączenia do bazy danych")

        schema = self.databaseWidget.selected_schema or "public"

        out_dir = Path(self.dst_datasource_name())
        out_dir.mkdir(parents=True, exist_ok=True)
        pkg_prefix = out_dir.parent.name

        md = QgsProviderRegistry.instance().providerMetadata("postgres")
        conn = md.createConnection(uri.uri(), {})

        sql = f"""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = '{schema}'
              AND table_name LIKE 'ot\\_%'
            ORDER BY table_name
        """
        rows = conn.executeSql(sql)
        if not rows:
            raise InputError(f"Nie znaleziono tabel z prefixem ot_ w schemacie {schema}")

        dsco = self.dataset_creation_options()
        options_common = []
        options_common.append('-f "GMLAS"')
        options_common.append(f"-t_srs {self.srsSelectionWidget.crs().authid()}")
        options_common.append(f"-dsco CONFIG_FILE={dsco['CONFIG_FILE']}")
        if "INPUT_XSD" in dsco:
            options_common.append(f"-dsco INPUT_XSD={dsco['INPUT_XSD']}")

        pg_conn = f"PG:{uri.uri()}"

        params_list = []
        for (table_name,) in rows:
            final_name = f"{pkg_prefix}__{table_name.upper()}.xml"
            out_file = out_dir / final_name

            params_list.append({
                "OUTPUT": str(out_file),
                "PG_CONN": pg_conn,
                "LAYER": table_name,  # <-- kluczowe: bez 'public.'
                "OPTIONS": " ".join(options_common),
            })

        return params_list

    def patch_bdot_featurecollection_root(self, file_path: str, layer_name: str) -> None:
        file_path = str(file_path)
        layer_upper = layer_name.upper()
        gml_id_value = f"GUGiK_{layer_upper}"

        # namespace URI
        NS_WFS = "http://www.opengis.net/wfs/2.0"
        NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"
        NS_XLINK = "http://www.w3.org/1999/xlink"
        NS_GML = "http://www.opengis.net/gml/3.2"
        NS_OT = "urn:gugik:specyfikacje:gmlas:bazaDanychObiektowTopograficznych10k:2.0"

        parser = etree.XMLParser(remove_blank_text=False, recover=True)
        tree = etree.parse(file_path, parser)
        old_root = tree.getroot()

        # === 1️⃣ NOWY ROOT gml:FeatureCollection ===
        nsmap = {
            "xsi": NS_XSI,
            "xlink": NS_XLINK,
            "gml": NS_GML,
            "ot": NS_OT,
        }

        new_root = etree.Element(
            etree.QName(NS_GML, "FeatureCollection"),
            nsmap=nsmap
        )

        new_root.set(etree.QName(NS_GML, "id"), gml_id_value)
        new_root.set(
            etree.QName(NS_XSI, "schemaLocation"),
            f"{NS_OT} ../XSD/BDOT10k_BDOO.xsd"
        )

        # === 2️⃣ PRZENIESIENIE DZIECI + zamiana wfs:member ===
        for child in list(old_root):
            old_root.remove(child)

            if child.tag == etree.QName(NS_WFS, "member"):
                new_child = etree.Element(etree.QName(NS_GML, "featureMember"))

                for sub in list(child):
                    child.remove(sub)
                    new_child.append(sub)

                new_root.append(new_child)
            else:
                new_root.append(child)

        tree._setroot(new_root)

        # === 3️⃣ ZMIANA srsName URL → EPSG:2180 ===
        # for elem in new_root.xpath(".//*[@srsName]"):
        #     srs = elem.get("srsName")
        #     if srs == "http://www.opengis.net/def/crs/EPSG/0/2180":
        #         elem.set("srsName", "EPSG:2180")

        # === 4️⃣ WYCZYSZCZENIE .geom0 ===
        # przypadek: <ot:geometria>... .geom0</ot:geometria>
        # for elem in new_root.iter():
        #     if elem.text and ".geom0" in elem.text:
        #         elem.text = elem.text.replace(".geom0", "").strip() or None

        # zapis
        Path(file_path).write_bytes(
            etree.tostring(
                tree,
                xml_declaration=True,
                encoding="UTF-8",
                pretty_print=True
            )
        )

        self.log(
            message=f"XML patched: root, member, srsName, geom0 ({layer_upper})",
            log_level=3
        )

    def strip_geom0_fast(sel, xml_path: str) -> None:
        p = Path(xml_path)

        text = p.read_text(encoding="UTF-8")

        # usuwa WYŁĄCZNIE ".geom0" w atrybutach
        text = re.sub(r'\.geom0\b', '', text)
        text = re.sub(r'http://www.opengis.net/def/crs/EPSG/0/2180', 'EPSG:2180', text)


        p.write_text(text, encoding="UTF-8")

    def format_gml_coordinates(xml_path: str, decimals: int = 2) -> None:
        """
        Formatuje współrzędne w gml:pos i gml:posList do stałej liczby miejsc po przecinku.
        Np. 448869.2 -> 448869.20 (dla decimals=2)

        Działa na GML 3.2 (xmlns:gml="http://www.opengis.net/gml/3.2")
        """
        GML_NS = "http://www.opengis.net/gml/3.2"
        ns = {"gml": GML_NS}

        parser = etree.XMLParser(remove_blank_text=False, recover=True)
        tree = etree.parse(xml_path, parser)
        root = tree.getroot()

    def format_gml_coordinates(self, xml_path: str, decimals: int = 2) -> None:
        GML_NS = "http://www.opengis.net/gml/3.2"
        ns = {"gml": GML_NS}

        parser = etree.XMLParser(remove_blank_text=False, recover=True)
        tree = etree.parse(xml_path, parser)
        root = tree.getroot()

        def fmt_token(tok: str) -> str:
            try:
                val = float(tok)
            except ValueError:
                return tok
            return f"{val:.{decimals}f}"

        for tag in ("pos", "posList"):
            for el in root.xpath(f".//gml:{tag}", namespaces=ns):
                if el.text and el.text.strip():
                    parts = el.text.split()
                    el.text = " ".join(fmt_token(p) for p in parts)

        Path(xml_path).write_bytes(
            etree.tostring(
                tree,
                xml_declaration=True,
                encoding="UTF-8",
                pretty_print=True
            )
        )

    def accept(self):
        try:
            params_list = self.set_params()
            print(params_list)


            for params in params_list:
                # out_file = params["LAYER"].upper()
                # if params_list:
                #     raise InputError(f"Nie znaleziono tabel z prefixem ot_ w schemacie {out_file}")
                self.translate_processing_export(params)
                out_file = params["OUTPUT"]
                layer = params["LAYER"]  # np. ot_buit_p
                self.patch_bdot_featurecollection_root(out_file, layer)
                self.strip_geom0_fast(params["OUTPUT"])
                self.format_gml_coordinates(params["OUTPUT"], decimals=2)

                # Jeśli zaznaczono opcję aktualizacji ogr_pkid z geometrii
                # if self.updateXMLMetadaneCheckbox.isChecked():
                #     self.updateXMLMetadaneCheckbox(
                #         xml_path=gml_file,
                #         conn=conn,
                #         schema=schema
                #     )
        except InputError as e:
            e.show()
            return

        QDialog.accept(self)




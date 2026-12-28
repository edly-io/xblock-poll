"""
Tests for the course staff restriction on the CSV export handlers.
"""
import json
import sys
import unittest

import ddt
from mock import Mock, PropertyMock, patch
from xblock.field_data import DictFieldData
from xblock.fields import ScopeIds

from poll.poll import USER_IS_STAFF_ATTR, PollBlock, SurveyBlock
from poll.utils import DummyTranslationService
from ..utils import MockRuntime, make_request

NON_STAFF_SERVICES = {
    'learner': {'user': Mock(**{'get_current_user.return_value': Mock(opt_attrs={USER_IS_STAFF_ATTR: False})})},
    'no-staff-flag': {'user': Mock(**{'get_current_user.return_value': Mock(opt_attrs={})})},
    'no-user-service': {},
}


def staff_services():
    return {'user': Mock(**{'get_current_user.return_value': Mock(opt_attrs={USER_IS_STAFF_ATTR: True})})}


def make_block(block_class, services):
    services = dict(services, i18n=DummyTranslationService())
    scope_ids = ScopeIds('user', 'poll', 'definition-id', 'usage-id')
    return block_class(MockRuntime(services=services), DictFieldData({}), scope_ids)


def fake_tasks_module():
    """
    Stand-in for poll.tasks, which imports LMS-only modules.
    """
    pending = Mock(id='task-1', **{'ready.return_value': False})
    export_csv_data = Mock(**{'delay.return_value': pending, 'AsyncResult.return_value': pending})
    return Mock(export_csv_data=export_csv_data)


@ddt.ddt
class TestCSVExportAccess(unittest.TestCase):
    """
    Only course staff may start an export or read its status.
    """

    def call_handler(self, block, handler_name):
        tasks = fake_tasks_module()
        with patch.dict(sys.modules, {'poll.tasks': tasks}), \
                patch.object(type(block), 'download_url_for_last_report', new_callable=PropertyMock,
                             return_value=None):
            response = block.handle(handler_name, make_request('{}'))
        return response, tasks.export_csv_data

    @ddt.data(PollBlock, SurveyBlock)
    def test_staff_can_start_export(self, block_class):
        block = make_block(block_class, staff_services())

        response, export_csv_data = self.call_handler(block, 'csv_export')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.body.decode('utf-8'))['export_pending'])
        export_csv_data.delay.assert_called_once()
        self.assertEqual(block.active_export_task_id, 'task-1')

    @ddt.data(PollBlock, SurveyBlock)
    def test_staff_can_read_export_status(self, block_class):
        block = make_block(block_class, staff_services())

        response, _ = self.call_handler(block, 'get_export_status')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            json.loads(response.body.decode('utf-8')),
            {'export_pending': False, 'last_export_result': None, 'download_url': None},
        )

    @ddt.idata(
        (block_class, handler_name, case)
        for block_class in (PollBlock, SurveyBlock)
        for handler_name in ('csv_export', 'get_export_status')
        for case in sorted(NON_STAFF_SERVICES)
    )
    @ddt.unpack
    def test_non_staff_is_refused(self, block_class, handler_name, case):
        block = make_block(block_class, NON_STAFF_SERVICES[case])
        block.active_export_task_id = 'task-1'

        response, export_csv_data = self.call_handler(block, handler_name)

        self.assertEqual(response.status_code, 403)
        self.assertNotIn('download_url', json.loads(response.body.decode('utf-8')))
        export_csv_data.delay.assert_not_called()
        export_csv_data.AsyncResult.assert_not_called()
        self.assertEqual(block.active_export_task_id, 'task-1')


@ddt.ddt
class TestExportButtonVisibility(unittest.TestCase):
    """
    The export buttons are rendered only for users who may call the export handlers.
    """

    def render(self, block_class, services, context=None):
        block = make_block(block_class, services)
        block.runtime.local_resource_url = Mock(return_value='/static/resource')
        with patch.object(block_class, 'can_view_private_results', return_value=True):
            return block.student_view(context).content

    @ddt.data(PollBlock, SurveyBlock)
    def test_staff_sees_export_buttons(self, block_class):
        self.assertIn('export-results-button', self.render(block_class, staff_services()))

    @ddt.data(PollBlock, SurveyBlock)
    def test_results_viewer_without_staff_access_does_not_see_export_buttons(self, block_class):
        html = self.render(block_class, NON_STAFF_SERVICES['learner'])

        self.assertNotIn('export-results-button', html)
        self.assertNotIn('available for download in the LMS', html)

    @ddt.data(PollBlock, SurveyBlock)
    def test_studio_shows_lms_hint_instead_of_buttons(self, block_class):
        html = self.render(block_class, {}, context={'studio_edit': True})

        self.assertNotIn('export-results-button', html)
        self.assertIn('available for download in the LMS', html)
